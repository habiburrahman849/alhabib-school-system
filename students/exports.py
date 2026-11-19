from io import BytesIO

from PIL import Image, ImageOps
from django.contrib.auth.decorators import login_required
from django.http import FileResponse
from django.utils.text import slugify
from django.views.decorators.http import require_GET

from accounts.audit import record_event
from accounts.models import SystemSettings

from .services import related_students
from .views import enrollment_records, placement_staff, profile_placement, student_record


def add_rows(document, headings, rows):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    table = document.add_table(rows=1, cols=len(headings), style='Table Grid')
    borders = OxmlElement('w:tblBorders')
    for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        border = OxmlElement(f'w:{side}')
        border.set(qn('w:val'), 'single')
        border.set(qn('w:sz'), '4')
        border.set(qn('w:color'), 'D1D5DB')
        borders.append(border)
    table._tbl.tblPr.insert_element_before(borders, 'w:shd', 'w:tblLayout', 'w:tblCellMar', 'w:tblLook')
    for cell, heading in zip(table.rows[0].cells, headings):
        cell.paragraphs[0].add_run(heading).bold = True
        shading = OxmlElement('w:shd')
        shading.set(qn('w:fill'), 'F3F4F6')
        cell._tc.get_or_add_tcPr().append(shading)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for row in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            cell.text = str(value) if value not in ('', None) else '—'
    return table


def student_document(school_name, student, placement, history, siblings, exits, staff):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    document = Document()
    document.core_properties.author = school_name
    document.core_properties.title = f'Student profile for {student.full_name}'
    page = document.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.left_margin = page.right_margin = Mm(17)
    page.top_margin = page.bottom_margin = Mm(16)
    normal = document.styles['Normal']
    normal.font.name = 'Calibri'
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(4)
    for name in ('Title', 'Heading 1'):
        style = document.styles[name]
        style.font.color.rgb = RGBColor.from_string('111827')
    title_properties = document.styles['Title']._element.pPr
    title_border = title_properties.find(qn('w:pBdr'))
    if title_border is not None:
        title_properties.remove(title_border)
    document.add_paragraph(school_name).runs[0].bold = True
    document.add_paragraph('Student profile', style='Title')
    document.add_paragraph(student.full_name).runs[0].bold = True
    if student.photo:
        try:
            with student.photo.open('rb') as source, Image.open(source) as image:
                thumbnail = ImageOps.exif_transpose(image)
                thumbnail.thumbnail((400, 400))
                picture = BytesIO()
                thumbnail.convert('RGB').save(picture, format='PNG')
            picture.seek(0)
            photo = document.add_picture(picture, width=Mm(28))
            photo._inline.docPr.set('descr', f'Student photo of {student.full_name}')
        except (OSError, ValueError, Image.DecompressionBombError):
            pass

    document.add_heading('Student details', level=1)
    add_rows(document, ('Field', 'Details'), [
        ('Registration no.', student.registration_no),
        ('GR no.', student.gr_no),
        ('Status', student.get_status_display()),
        ('Current class and section', f'{placement.school_class} / {placement.section.section_name}' if placement else ''),
        ('Roll no.', placement.roll_no if placement else None),
        ('Class teacher', staff.teacher.get_full_name() or staff.teacher.username if staff and staff.teacher else ''),
        ('Father’s name', student.father_name),
        ('Guardian', f'{student.guardian.full_name} ({student.guardian.relation_label})'),
        ('Guardian occupation', student.guardian.occupation_label),
        ('Guardian phone', student.guardian.phone),
        ('Guardian WhatsApp', student.guardian.whatsapp),
        ('Character certificate', 'Received' if student.character_certificate_received else 'Pending'),
    ])
    document.add_heading('Enrollment history', level=1)
    if history:
        add_rows(document, ('Academic year', 'Class', 'Section', 'Roll no.', 'Result'), [
            (entry.academic_year.year_name, entry.school_class.class_name, entry.section.section_name,
             entry.roll_no, entry.get_result_display()) for entry in history
        ])
    else:
        document.add_paragraph('No enrollments recorded.')
    document.add_heading('Siblings', level=1)
    if siblings:
        add_rows(document, ('Name', 'Registration no.', 'Relationship'), [
            (person.full_name, person.registration_no, relationship) for person, relationship in siblings
        ])
    else:
        document.add_paragraph('No sibling records.')
    if exits:
        document.add_heading('Exit history', level=1)
        add_rows(document, ('Date', 'Exit type'), [(entry.exit_date.strftime('%d %b %Y'), entry.get_exit_type_display())
                                                  for entry in exits])
    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output


@login_required
@require_GET
def word_profile(request, pk):
    student = student_record(pk)
    name = SystemSettings.objects.filter(pk='SchoolName').values_list('setting_value', flat=True).first()
    placement = profile_placement(student)
    history = list(enrollment_records().filter(student=student).order_by('-academic_year__start_date', '-pk'))
    automatic, manual = related_students(student)
    siblings = [(person, 'Same guardian') for person in automatic]
    siblings.extend((person, 'Step-sibling or cousin') for person in manual)
    document = student_document(name or 'Al-Habib School', student, placement, history, siblings,
                                list(student.exits.all()), placement_staff(placement))
    record_event(request.user, 'Print', student, after={'format': 'Word'})
    basename = slugify(student.registration_no) or str(student.pk)
    response = FileResponse(document, as_attachment=True, filename=f'student-{basename}.docx',
                            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    response['Cache-Control'] = 'private, no-store'
    return response
