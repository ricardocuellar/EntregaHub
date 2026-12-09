from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import DependencyError, FileNotDecryptedError, PdfReadError
from rest_framework.exceptions import ValidationError


MAX_PDF_SIZE = 10_485_760


def validate_pdf(upload):
    """Validate a seekable PDF upload and preserve its original cursor.

    Declared MIME is only a client hint; acceptance depends on the bytes.
    This checks readability, not malware or active-content removal.
    """
    position = upload.tell()
    try:
        # Measure the stream itself before reading/parsing, not client metadata.
        upload.seek(0, 2)
        size = upload.tell()
        if size == 0:
            raise ValidationError('El PDF no puede estar vacío.', code='empty')
        if size > MAX_PDF_SIZE:
            raise ValidationError(
                'El PDF no debe superar 10 485 760 bytes (10 MiB).', code='too_large',
            )
        if Path(upload.name).suffix.lower() != '.pdf':
            raise ValidationError('El archivo debe tener extensión .pdf.', code='extension')

        upload.seek(0)
        if upload.read(5) != b'%PDF-':
            raise ValidationError('El archivo no tiene una firma PDF válida.', code='signature')

        upload.seek(0)
        try:
            reader = PdfReader(upload, strict=True)
            if not reader.pages:
                raise PdfReadError('PDF without pages')
            # Pages and content streams are lazy: constructing a reader alone
            # does not establish that they can be inspected.
            for page in reader.pages:
                page.mediabox
                contents = page.get_contents()
                if contents is not None:
                    contents.operations
        except (FileNotDecryptedError, DependencyError) as exc:
            raise ValidationError(
                'No se puede inspeccionar el PDF cifrado. Sube una copia sin contraseña.',
                code='encrypted',
            ) from exc
        except Exception as exc:
            # Malformed PDFs can also raise built-in exceptions inside pypdf.
            # Keep this boundary limited to the external parser and lazy reads.
            raise ValidationError(
                'El PDF está malformado o su estructura no se puede leer.', code='invalid_pdf',
            ) from exc
    except (OSError, ValueError) as exc:
        raise ValidationError('No se pudo leer el archivo PDF.', code='unreadable') from exc
    finally:
        upload.seek(position)
    return upload
