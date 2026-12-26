"""Xberg-based PDF processing pipeline.

This module isolates all Xberg-specific code for PDF processing.
The service layer should only interact with this module's public API,
allowing easy replacement of the PDF processing backend.
"""

import gc
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict

from xberg import ExtractInput, extract, ExtractionConfig

from ingestion.pdf_outline_inspector import (
    get_pdf_page_count,
    inspect_pdf_outline,
)

logger = logging.getLogger(__name__)


class BatchInfo(TypedDict):
    """Information about a processed batch."""

    batch_number: int
    start_page: int
    end_page: int
    description: str
    status: str
    success: bool


class PdfProcessingResult(TypedDict):
    """Result of PDF processing."""

    content: str
    total_pages: int
    processed_batches: list[BatchInfo]
    successful_batches: int
    failed_batches: int


class XbergPipeline:
    """Encapsulates the Xberg PDF processing pipeline.

    This class handles all Xberg-specific logic for converting PDFs to markdown,
    including batch processing, memory management, and smart batching based on
    PDF structure.
    """

    def __init__(
        self,
        ocr_batch_size: int = 4,
        layout_batch_size: int = 64,
        table_batch_size: int = 4,
        do_ocr: bool = False,
    ):
        # set up some stuff
        pass

    async def process_pdf(
        self,
        pdf_bytes: bytes,
        pdf_name: str,
        use_smart_batching: bool = True,
        memory_per_page_mb: float = 67.8,
    ) -> PdfProcessingResult:
        """Process a PDF file and return the extracted markdown content.

        Args:
            pdf_bytes: Raw PDF file data
            pdf_name: Name of the PDF file (for logging)
            use_smart_batching: If True, try to split batches at chapter boundaries
            memory_per_page_mb: Estimated memory per page for batch size calculation

        Returns:
            PdfProcessingResult with content and metadata

        """
        logger.info(f"Processing PDF: {pdf_name}")
        
        # I suppose we could toss multiple pdfs in here
        # is there some smart way we can use that?
        # think of a big pile we toss documents on
        # would be neat, if the user didn't have to do this individually
        # and it just happens in the background

        #### BEGIN XBERG REWRITE
        ## setting kind=bytes means that we handle the data in memory, no writing to the local FS as a temporary file
        xberg_result = await extract(
            ExtractInput(
                kind="bytes",
                bytes=pdf_bytes,
                mime_type="application/pdf",
                filename=pdf_name,
                # i feel like we should not need this, lets see how that goes
                #uri=pdf_name,
            ),
            config=config)

       # this is obviously very naive
       # TODO: figure out whether we can keep returning the values we currently return as bogus numbers
       # otherwise, get rid of em
        return PdfProcessingResult(
            content=xberg_result.results[0].content,
            total_pages=0,
            processed_batches=1,
            successful_batches=1,
            failed_batches=0,
        )
        #### END XBERG REWRITE

        return result

    def _process_batches(
        self,
        pdf_path: Path,
        batches: list[tuple[int, int, str]],
        total_pages: int,
    ) -> PdfProcessingResult:

        return PdfProcessingResult(
            content=concatenated_content,
            total_pages=total_pages,
            processed_batches=processed_batches,
            successful_batches=successful_batches,
            failed_batches=failed_batches,
        )
