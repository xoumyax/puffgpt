"""Reads part of a PDF and exits, so its memory goes back to the Mac.

  worker.py info IN                          prints {"pages": n} or {"error": "password" | "damaged"}
  worker.py docling|plain IN OUT FIRST LAST  writes the pages to OUT
  worker.py fetch                            downloads Docling's models once
"""

import json
import sys
from pathlib import Path


def info(source):
    import pypdfium2

    try:
        return {"pages": len(pypdfium2.PdfDocument(source))}
    except pypdfium2.PdfiumError as error:
        return {"error": "password" if "password" in str(error).lower() else "damaged"}


def plain(source, first, last):
    import pypdfium2

    document = pypdfium2.PdfDocument(source)
    pages = (document[n].get_textpage().get_text_bounded() for n in range(first - 1, last))
    return "\n\n".join(p.replace("\r\n", "\n") for p in pages)


def converter():
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.datamodel.settings import settings
    from docling.document_converter import DocumentConverter, PdfFormatOption

    settings.perf.page_batch_size = 1
    options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=True,
        layout_batch_size=1,
        table_batch_size=1,
        accelerator_options=AcceleratorOptions(device="cpu", num_threads=4),
    )
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )


def docling(source, first, last):
    from docling.datamodel.base_models import DocumentStream
    from io import BytesIO

    # The stored file has no extension, so its type is given here
    stream = DocumentStream(name="file.pdf", stream=BytesIO(Path(source).read_bytes()))
    result = converter().convert(stream, page_range=(first, last))
    return result.document.export_to_markdown(image_placeholder="")


def main():
    mode, *args = sys.argv[1:]
    if mode == "info":
        print(json.dumps(info(args[0])))
    elif mode == "fetch":
        from docling.datamodel.base_models import InputFormat

        converter().initialize_pipeline(InputFormat.PDF)
    else:
        source, out, first, last = args
        text = {"docling": docling, "plain": plain}[mode](source, int(first), int(last))
        Path(out).write_text(text, encoding="utf-8")


main()
