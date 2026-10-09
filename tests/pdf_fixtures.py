"""Small, deterministic PDFs for parser and browser checks (no user documents)."""
import io
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, NumberObject, DecodedStreamObject


def make_pdf(pages, *, title='PDF Listening Check', author='Margin test', bookmarks=(), password=None):
    """Pages contain (x, y, text[, font_size]) lines, 'scan', or []."""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        resources = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        page[NameObject('/Resources')] = resources
        stream = DecodedStreamObject()
        if lines == 'scan':
            image = DecodedStreamObject()
            image.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                NameObject('/Width'): NumberObject(1), NameObject('/Height'): NumberObject(1),
                NameObject('/ColorSpace'): NameObject('/DeviceRGB'), NameObject('/BitsPerComponent'): NumberObject(8)})
            image.set_data(b'\xc0\xc0\xc0')
            resources[NameObject('/XObject')] = DictionaryObject({NameObject('/I1'): writer._add_object(image)})
            stream.set_data(b'q 612 0 0 792 0 0 cm /I1 Do Q')
        else:
            commands = []
            for line in lines:
                x, y, text = line[:3]
                size = line[3] if len(line) > 3 else 12
                literal = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
                commands.append(f'BT /F1 {size} Tf 1 0 0 1 {x} {y} Tm ({literal}) Tj ET')
            stream.set_data('\n'.join(commands).encode('cp1252'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    if title is not None:
        writer.add_metadata({'/Title': title, '/Author': author})
    for name, index in bookmarks:
        writer.add_outline_item(name, index)
    if password is not None:
        writer.encrypt(password)
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def listening_pdf():
    return make_pdf([
        [(72, 690, 'First, we listen.'), (72, 654, 'A PDF can become a book to listen to.'),
         (72, 638, 'Keep a thought and return to it later.'), (300, 36, '1')],
        [(72, 690, 'Then, we continue.'), (72, 654, 'The next page keeps our place in the original PDF.'),
         (72, 618, 'Highlights keep the words and the page number together.'), (300, 36, '2')],
        [(72, 690, 'A new section.'), (72, 654, 'Listening moves forward from section to section.'),
         (72, 618, 'Download the whole book to listen on your phone.'), (300, 36, '3')]
    ], bookmarks=[('Beginning', 0), ('Continuing', 2)])
