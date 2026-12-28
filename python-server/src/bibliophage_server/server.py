import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from bibliophage.v1alpha3.chat_connect import ChatServiceASGIApplication
from bibliophage.v1alpha3.document_connect import DocumentServiceASGIApplication
from bibliophage.v1alpha3.embedding_connect import EmbeddingServiceASGIApplication
from bibliophage.v1alpha3.graph_connect import GraphServiceASGIApplication
from bibliophage.v1alpha3.pdf_connect import PdfServiceASGIApplication
from bibliophage.v1alpha3.tag_connect import TagServiceASGIApplication
from bibliophage_server.chat.service import ChatServiceImplementation
from bibliophage_server.config import EMBEDDING_DIMENSION
from bibliophage_server.db import postgres_db
from bibliophage_server.documents.service import DocumentServiceImplementation
from bibliophage_server.embeddings.model import embed_query
from bibliophage_server.embeddings.service import EmbeddingServiceImplementation
from bibliophage_server.graph.service import GraphServiceImplementation
from bibliophage_server.ingestion.service import LoadingServiceImplementation
from bibliophage_server.logging_interceptor import LoggingInterceptor
from bibliophage_server.tags.service import TagServiceImplementation


def configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(asctime)s %(name)s  %(message)s",
        stream=sys.stdout,
    )


configure_logging()

logger = logging.getLogger(__name__)


# Initialise database on startup
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan - startup and shutdown."""
    db = postgres_db.get_postgres_db()
    await db.ensure_initialised()
    await db.initialise_schema()

    # Pre-warm the embedding path (first real call to llama-server's
    # /v1/embeddings) at a visible log line rather than inside a user's first
    # request, and assert the model's output width equals EMBEDDING_DIMENSION.
    # That constant must match the `embedding VECTOR(N)` column in
    # db/schema/vectors.sql; a mismatch corrupts similarity search silently, so
    # we fail loudly here instead.
    logger.info("Pre-warming embedding model...")
    actual_dim = len(embed_query("dimension probe"))
    if actual_dim != EMBEDDING_DIMENSION:
        print(  # noqa: T201 - intentional user-facing stderr message, not logging
            f"error: embedding model returns {actual_dim}-dim vectors but "
            f"EMBEDDING_DIMENSION is {EMBEDDING_DIMENSION} (must match the "
            f"VECTOR(N) column in vectors.sql). Fix [embedding].model_name or "
            f"the dimension constant + schema before starting.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    logger.info("Embedding model ready (dim %d)", actual_dim)

    yield
    # clean up before shutdown
    await postgres_db.close_database()


# this is the core of our API application,
# https://fastapi.tiangolo.com/reference/fastapi/
# when we run `uvicorn server:api_server`, we are effectively telling uvicorn
# look in the module "server", which corresponds to `server.py` and from that module
# import `api_server` and execute `uvicorn.run(api_server)`
# where uvicorn will look for this object depends on the python path but we are keeping
# it simple for now and run everything from the same directory
# uvicorn is just the ASGI server; it parses bytes, builds the scope dict,
# and hands the request to api_server. It has no opinions about CORS or routing.
#   uvicorn docs: https://www.uvicorn.org/
# TODO: We can make  all kinds of configurations for this API, e.g.
# for interactive API documentation
# https://fastapi.tiangolo.com/reference/fastapi/#fastapi.FastAPI--example
api_server = FastAPI(lifespan=lifespan)

# CORS, so Vue can call the server
# https://fastapi.tiangolo.com/tutorial/cors/
# Browsers will ask a server they talk to whether that server likes the idea of being
# talked to by a client from a given origin
# this prevents malicious websites from hijacking a user's browser and talking to the backend
# i suppose it would not be great if someone could have his LLM API Tokens stolen
# Background reading:
#   MDN's CORS overview (start here if you've never seen this before):
#     https://developer.mozilla.org/en-US/docs/Web/HTTP/CORS
#   The actual living standard (the W3C/Fetch spec defining preflight, etc.):
#     https://fetch.spec.whatwg.org/#http-cors-protocol
#   Starlette's CORSMiddleware reference (every keyword arg below is documented here):
#     https://www.starlette.io/middleware/#corsmiddleware
#   FastAPI's middleware mechanics (explains what add_middleware actually does):
#     https://fastapi.tiangolo.com/advanced/middleware/
# TODO: Would be neat to have this set up properly anyway as a finger exercise
# TODO: Think about whether we want to  restrict and/or configure this somehow
api_server.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# instantiate each of our Service Implementations of the Service Interfaces generated for us
# toss our instantiated implementation into the generated wrapper so we don't need to think about
# how all the communication works
## interceptors are shared across endpoints below, so exceptions from every
## service get logged with a traceback before connect-python converts them
## into a generic 500 (see logging_interceptor.py for why this is needed)
_interceptors = [LoggingInterceptor()]

service_endpoints = [
    PdfServiceASGIApplication(
        service=LoadingServiceImplementation(), interceptors=_interceptors
    ),
    TagServiceASGIApplication(
        service=TagServiceImplementation(), interceptors=_interceptors
    ),
    DocumentServiceASGIApplication(
        service=DocumentServiceImplementation(), interceptors=_interceptors
    ),
    ChatServiceASGIApplication(
        service=ChatServiceImplementation(), interceptors=_interceptors
    ),
    EmbeddingServiceASGIApplication(
        service=EmbeddingServiceImplementation(), interceptors=_interceptors
    ),
    GraphServiceASGIApplication(
        service=GraphServiceImplementation(), interceptors=_interceptors
    ),
]

# ASGI (Asynchronous Server Gateway Interface) is a python concept for
# how web applications can talk to web servers
# https://asgi.readthedocs.io/en/latest/
# in this case, Connect RPC uses it as a standard for talking to Connect Servers
# the protoc plugin generated ASGI application wrappers for us, that do all the
# ASGI stuff without us having to use our poor brains too much
# that's different from how it works with gRPC, but let's just go with it


# mount the ConnectRPC wrapped application
# Mounted sub-apps inherit the parent's middleware stack — the top-level
# add_middleware(CORSMiddleware, ...) above is what serves CORS responses
# for requests routed here
#   FastAPI sub-applications:
#     https://fastapi.tiangolo.com/advanced/sub-applications/
#   Starlette routing / Mount (the layer under FastAPI's .mount()):
#     https://www.starlette.io/routing/#submounting-routes
for endpoint in service_endpoints:
    api_server.mount(endpoint.path, endpoint)
