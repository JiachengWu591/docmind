"""Ingestion: from an uploaded file to chunks with their places in the PDF.

convert.py      file -> PDF
parser.py       PDF -> blocks (Docling; the only module that needs the `ingest` extra)
blocks.py       what a block is
docling_doc.py  Docling's result -> blocks
join.py         paragraphs and tables that continue on the next page
describe.py     words for pictures
chunk.py        blocks -> chunks
pipeline.py     all of it in order
worker.py       takes documents from the queue and stores the results
"""
