from django.db import connections


def lock_student_records(using='default'):
    """Serialize admissions and enrollment numbering within the transaction."""
    connection = connections[using]
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [41268, 2])
