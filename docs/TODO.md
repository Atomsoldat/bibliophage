Database setup sucks, trips over itself when starting with a previously setup database. Fix pls
Nuke Containers and volumes nukes LLM model weights. That is too egregious and should be a separate button

It would be neat, if the frontend code was also prefixed in the tauri application output, the same way postgres and llama.cpp are

The buttons for embedding documents in the UI are not easily visible in the tiny sidebar anymore, we should redesign that.

Probably have the column selector seperated out and always visible
and allow expanding the sidebar as needed, if someone wants to do more with the columns. By default documents should be sorted by last accessed (i think that needs a new column)

Persist unfinished changes to a kind of "unfinished business" table, offer to recreate them on restart. Periodically clean up or evict after X unsaved changes have accumulated

We might want to expose the ability to use OCR for handwritten notes or Scanned PDFs https://docling-project.github.io/docling/reference/pipeline_options/#docling.datamodel.pipeline_options.PdfPipelineOptions.do_ocr 

Hindsight logs stuff like this during startup. Looks like a download. I would rather it didnt have to do that.
[hindsight] 2026-12-30 08:25:22,915 - INFO - httpx2 - HTTP Request: GET https://huggingface.co/api/models/hindsight-ai/hs-rerank-1/revision/main "HTTP/1.1 200 OK"
[hindsight] Fetching 1 files: 100%|██████████| 1/1 [00:00<00:00, 2413.29it/s]

If we come across an already running child process, currently, we just say "Okay then" and use it. We don't gather logs or try to shut it down, when we exit, because we don't
have a handle on that process.

Downloading of stuff we need should be unified, no matter if its LLM weights or external binaries

Saving a document should return success when the primary database is done writing


llama.cpp seems to not be properly terminated when hitting CTRL+C

visual indicator for context usage / overflow

Allow configuration of llm related parameters for llama.cpp. Maybe we can define a kind of generic "subprocess args" config parameter for each child process, then we don't have to route everyhing through individual config bits

We are currently retaining agent and user responses as one memory in hindsight. This may or may not be ideal. Review, whether we want to split this by storing them separately.
