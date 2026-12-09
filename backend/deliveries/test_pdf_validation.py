from tempfile import TemporaryFile
from unittest.mock import patch

from django.core.files.uploadedfile import UploadedFile
from django.test import SimpleTestCase
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError, PdfReadError
from pypdf.generic import DecodedStreamObject
from rest_framework import serializers

from deliveries.validators import MAX_PDF_SIZE, validate_pdf


class PDFFieldSerializer(serializers.Serializer):
    pdf = serializers.FileField(validators=[validate_pdf], allow_empty_file=True)


class PDFValidationTests(SimpleTestCase):
    def upload(self, data=b'', name='informe.pdf', content_type='application/pdf'):
        stream = self.enterContext(TemporaryFile(mode='w+b'))
        stream.write(data)
        stream.seek(0)
        return UploadedFile(stream, name=name, content_type=content_type, size=len(data))

    def pdf(self, *, size=None, password=None, pages=1):
        upload = self.upload()
        writer = PdfWriter()
        contents = DecodedStreamObject()
        if pages:
            page = writer.add_blank_page(width=72, height=72)
            page.replace_contents(contents)
        if password is not None:
            writer.encrypt(password, algorithm='RC4-128')
        padding = 0
        for _ in range(6):
            # Whitespace inside a real page content stream, with /Length and
            # xref offsets written by pypdf; never append arbitrary file bytes.
            contents.set_data(b'q\n' + b' ' * padding + b'Q\n')
            upload.seek(0)
            upload.truncate()
            writer.write(upload)
            length = upload.tell()
            if size is None or length == size:
                upload.size = length
                upload.seek(0)
                return upload
            padding += size - length
            self.assertGreaterEqual(padding, 0)
        self.fail('Could not generate a PDF of the requested exact size')

    def assert_rejected(self, upload, code):
        position = upload.tell()
        serializer = PDFFieldSerializer(data={'pdf': upload})
        self.assertFalse(serializer.is_valid())
        self.assertEqual(set(serializer.errors), {'pdf'})
        self.assertEqual(serializer.errors['pdf'][0].code, code)
        self.assertTrue(str(serializer.errors['pdf'][0]))
        self.assertEqual(upload.tell(), position)

    def test_small_valid_pdf_and_cursor_preserved_on_retries(self):
        upload = self.pdf()
        upload.seek(7)
        for _ in range(2):
            self.assertIs(validate_pdf(upload), upload)
            self.assertEqual(upload.tell(), 7)
        upload.seek(0)
        serializer = PDFFieldSerializer(data={'pdf': upload})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_uppercase_extension(self):
        upload = self.pdf()
        upload.name = 'informe.PDF'
        self.assertIs(validate_pdf(upload), upload)

    def test_exact_limit_is_readable_and_accepted(self):
        upload = self.pdf(size=MAX_PDF_SIZE)
        upload.seek(0, 2)
        self.assertEqual(upload.tell(), 10_485_760)
        upload.seek(0)
        reader = PdfReader(upload, strict=True)
        self.assertEqual(len(reader.pages), 1)
        contents = reader.pages[0].get_contents()
        self.assertGreater(len(contents.get_data()), 10_000_000)
        self.assertEqual([operator for _, operator in contents.operations], [b'q', b'Q'])
        upload.seek(0)
        self.assertIs(validate_pdf(upload), upload)
        self.assertEqual(upload.tell(), 0)

    def test_one_byte_over_limit_rejected_before_read_or_parse(self):
        upload = self.pdf(size=MAX_PDF_SIZE + 1)
        # Even inaccurate upload metadata must not bypass the actual limit.
        upload.size = 1
        upload.seek(9)
        with patch('deliveries.validators.PdfReader') as reader:
            with patch.object(upload.file, 'read', wraps=upload.file.read) as read:
                self.assert_rejected(upload, 'too_large')
                reader.assert_not_called()
                read.assert_not_called()

    def test_empty_pdf(self):
        self.assert_rejected(self.upload(), 'empty')

    def test_renamed_text_with_pdf_mime(self):
        upload = self.upload(b'Esto es texto, no un PDF.')
        upload.seek(3)
        self.assert_rejected(upload, 'signature')

    def test_wrong_extension(self):
        upload = self.pdf()
        upload.name = 'informe.txt'
        self.assert_rejected(upload, 'extension')

    def test_mime_is_not_required_for_a_readable_pdf(self):
        for mime in ('application/octet-stream', 'text/plain', None):
            with self.subTest(mime=mime):
                upload = self.pdf()
                upload.content_type = mime
                self.assertIs(validate_pdf(upload), upload)

    def test_signature_without_structure(self):
        self.assert_rejected(self.upload(b'%PDF-1.7\nEstructura rota\n%%EOF\n'), 'invalid_pdf')

    def test_broken_xref_rejected_with_strict_reading(self):
        upload = self.pdf()
        data = upload.read()
        prefix, _ = data.rsplit(b'startxref\n', 1)
        self.assert_rejected(self.upload(prefix + b'startxref\n1\n%%EOF\n'), 'invalid_pdf')

    def test_broken_page_tree(self):
        upload = self.pdf()
        data = upload.read().replace(b'/Kids [', b'/Kids 0', 1)
        self.assert_rejected(self.upload(data), 'invalid_pdf')

    def test_broken_page_content(self):
        upload = self.pdf()
        data = upload.read().replace(b'q\nQ\n', b'(\nQ\n', 1)
        self.assert_rejected(self.upload(data), 'invalid_pdf')

    def test_no_pages(self):
        self.assert_rejected(self.pdf(pages=0), 'invalid_pdf')

    def test_password_encrypted_pdf_is_not_inspectable(self):
        upload = self.pdf(password='solo-prueba')
        reader = PdfReader(upload, strict=True)
        self.assertTrue(reader.is_encrypted)
        with self.assertRaises(PdfReadError):
            len(reader.pages)
        upload.seek(5)
        self.assert_rejected(upload, 'encrypted')

    def test_inspectable_encryption_with_empty_password(self):
        self.assertIsNotNone(validate_pdf(self.pdf(password='')))

    def test_parser_errors_become_field_messages_and_restore_cursor(self):
        for error, code in ((PdfReadError('broken'), 'invalid_pdf'),
                            (ValueError('broken'), 'invalid_pdf'),
                            (TypeError('broken'), 'invalid_pdf'),
                            (DependencyError('AES unavailable'), 'encrypted')):
            with self.subTest(error=type(error).__name__):
                upload = self.pdf()
                upload.seek(4)
                with patch('deliveries.validators.PdfReader', side_effect=error):
                    self.assert_rejected(upload, code)

    def test_file_read_error_becomes_field_message(self):
        upload = self.pdf()
        upload.seek(3)
        with patch.object(upload.file, 'read', side_effect=OSError('read failed')):
            self.assert_rejected(upload, 'unreadable')
