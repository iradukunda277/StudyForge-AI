import io

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def register_browser(browser,email='owner@example.com',password='A private study passphrase 42'):
    csrf=browser.get('/api/auth/session').json()['csrf_token']
    response=browser.post('/api/auth/register',headers={'X-StudyForge-Request':'1','X-CSRF-Token':csrf},
                          json={'email':email,'password':password})
    assert response.status_code==201,response.text
    return {'X-StudyForge-Request':'1','X-CSRF-Token':response.json()['csrf_token']}


def text_pdf(pages):
    """Create a small text-layer PDF without external fixtures."""
    writer = PdfWriter()
    font = DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'),
    })
    font_ref = writer._add_object(font)
    for value in pages:
        page = writer.add_blank_page(width=600, height=800)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref})
        })
        escaped = value.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 11 Tf 40 750 Td ({escaped}) Tj ET'.encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
