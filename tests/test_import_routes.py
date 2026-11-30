import csv
import io
import re
import sqlite3
import unittest
from unittest.mock import patch
from openpyxl import Workbook

from ponto_apoio import create_app
from ponto_apoio.database import SCHEMA


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.patch_db = patch('ponto_apoio.routes.students.get_db', return_value=self.db)
        self.patch_db.start()
        with patch('ponto_apoio.init_database'):
            self.app = create_app()
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'token'

    def tearDown(self):
        self.patch_db.stop()
        self.db.close()

    def upload(self, content=b'Nome\nAna Silva\nBruno Souza\n', filename='alunos.csv', separator='auto'):
        return self.client.post('/import', data={'_csrf_token': 'token', 'csv_separator': separator, 'file': (io.BytesIO(content), filename)})

    def test_import_uses_server_copy_and_cannot_repeat(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'name="rows"', response.data)
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'rows': '[]'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM pending_imports').fetchone()[0], 0)
        self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0'})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 2)

    def test_cancel_and_invalid_column(self):
        self.upload()
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '99'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 0)
        self.client.get('/import')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM pending_imports').fetchone()[0], 0)

    def test_expired_and_invalid_file(self):
        self.upload()
        self.db.execute("UPDATE pending_imports SET created_at=datetime('now', '-2 days')")
        self.db.commit()
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 0)
        self.assertEqual(self.upload(b'not an excel file', 'alunos.xlsx').status_code, 302)

    def test_optional_contacts_and_invalid_rows(self):
        content = ('Nome,Telefone,Email\n'
                   'Ana Silva,+55 (11) 99999-9999,ana@example.org\n'
                   'Bruno Souza,,\n'
                   'Carla Lima,abc,carla@example.org\n'
                   'Daniel Silva,5511999999999,email-invalido\n').encode()
        self.assertEqual(self.upload(content).status_code, 200)
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'email_column': '2'}, follow_redirects=True)
        self.assertIn('Linha 4: telefone inválido'.encode(), response.data)
        self.assertIn('Linha 5: e-mail inválido'.encode(), response.data)
        rows = self.db.execute('SELECT full_name, phone, email FROM students ORDER BY full_name').fetchall()
        self.assertEqual([tuple(row) for row in rows], [('Ana Silva', '5511999999999', 'ana@example.org'), ('Bruno Souza', '', '')])

    def test_existing_student_is_not_overwritten(self):
        self.db.execute("INSERT INTO students (full_name, first_name, phone, email) VALUES ('Ana Silva', 'Ana', '5511888888888', 'antigo@example.org')")
        self.db.commit()
        self.upload(b'Nome,Telefone,Email\nAna Silva,5511999999999,novo@example.org\n')
        self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'email_column': '2'})
        self.assertEqual(tuple(self.db.execute('SELECT phone, email FROM students').fetchone()), ('5511888888888', 'antigo@example.org'))

    def test_contact_review_preserves_filled_fields_and_skips_ambiguous_names(self):
        self.db.executemany("INSERT INTO students (full_name, first_name, phone) VALUES (?, ?, ?)",
                            [('Ana Silva', 'Ana', '123'), ('Bia Lima', 'Bia', ''),
                             ('Bia Lima', 'Bia', ''), ('Carla Souza', 'Carla', '')])
        self.db.commit()
        self.upload(b'Nome,Telefone,Email\nana  silva,456,ana@example.org\nBia Lima,789,\n'
                    b'Carla Souza,123,\nCarla Souza,456,\nNovo Aluno,,\n')
        response = self.client.post('/import/confirm', data={
            '_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'email_column': '2',
            'update_contacts': 'yes',
        })
        self.assertIn(b'E-mail: ana@example.org', response.data)
        self.assertIn(b'repetido na planilha', response.data)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 4)
        self.assertFalse(self.db.execute("SELECT email FROM students WHERE first_name='Ana'").fetchone()[0])
        review_id = re.search(rb'name="review_id" value="([^"]+)"', response.data)[1].decode()
        response = self.client.post('/import/confirm', data={
            '_csrf_token': 'token', 'apply_review': 'yes', 'review_id': review_id,
        }, follow_redirects=True)
        self.assertIn(b'1 cadastro(s) atualizado(s)', response.data)
        rows = self.db.execute('SELECT phone, email FROM students ORDER BY id').fetchall()
        self.assertEqual([tuple(row) for row in rows],
                         [('123', 'ana@example.org'), ('', None), ('', None), ('', None), ('', '')])

    def test_contact_review_requires_confirmation_again_after_a_student_changes(self):
        self.db.execute("INSERT INTO students (full_name, first_name) VALUES ('Ana Silva', 'Ana')")
        self.db.commit()
        self.upload(b'Nome,Telefone\nAna Silva,123\nNovo Aluno,456\n')
        response = self.client.post('/import/confirm', data={
            '_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'update_contacts': 'yes',
        })
        review_id = re.search(rb'name="review_id" value="([^"]+)"', response.data)[1].decode()
        self.db.execute("UPDATE students SET phone='789'")
        self.db.commit()
        response = self.client.post('/import/confirm', data={
            '_csrf_token': 'token', 'apply_review': 'yes', 'review_id': review_id,
        })
        self.assertIn(b'Os cadastros mudaram', response.data)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT phone FROM students').fetchone()[0], '789')

    def test_xlsx_and_column_validation(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['Nome', 'Telefone', 'Email'])
        sheet.append(['Joana Silva', 5511999999999, 'joana@example.org'])
        file = io.BytesIO()
        book.save(file)
        self.assertEqual(self.upload(file.getvalue(), 'alunos.xlsx').status_code, 200)
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '0', 'email_column': '2'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 0)
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'email_column': '2'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(tuple(self.db.execute('SELECT phone, email FROM students').fetchone()), ('5511999999999', 'joana@example.org'))

    def test_phone_decimal_zero_is_removed_without_changing_digits(self):
        self.upload(b'Nome,Telefone\nAna Silva,5519991604470.0\nBruno Souza,19991604470.0\nCarla Lima,5511999999999.5\n')
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1'}, follow_redirects=True)
        rows = self.db.execute('SELECT full_name, phone FROM students ORDER BY full_name').fetchall()
        self.assertEqual([tuple(row) for row in rows], [('Ana Silva', '5519991604470'), ('Bruno Souza', '19991604470')])
        self.assertIn('Linha 4: telefone inválido'.encode(), response.data)

    def test_semicolon_and_tab_are_detected_and_imported(self):
        for delimiter in (';', '\t', ','):
            with self.subTest(delimiter=repr(delimiter)):
                content = f'Nome{delimiter}Telefone{delimiter}Email\n"Ana, Silva"{delimiter}5511999999999{delimiter}ana@example.org\n'.encode()
                response = self.upload(content)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'Telefone', response.data)
                self.assertIn(b'ana@example.org', response.data)
                response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1', 'email_column': '2'})
                self.assertEqual(response.status_code, 302)
                row = self.db.execute("SELECT full_name, phone, email FROM students").fetchone()
                self.assertEqual(tuple(row), ('Ana, Silva', '5511999999999', 'ana@example.org'))
                self.db.execute('DELETE FROM students')
                self.db.commit()

    def test_ambiguous_inconsistent_and_wrong_separator_are_rejected(self):
        cases = [
            (b'Nome;Telefone,Email\nAna;123,ana@example.org\n', 'auto'),
            (b'Nome\nAna;123\n', 'auto'),
            (b'Nome;Telefone\nAna;123\n', 'comma'),
            (b'Nome;Telefone\nAna;123;extra\n', 'auto'),
            (b'Nome,Telefone\n"Ana,123\n', 'auto'),
        ]
        for content, separator in cases:
            with self.subTest(content=content):
                response = self.upload(content, separator=separator)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.db.execute('SELECT COUNT(*) FROM students').fetchone()[0], 0)
                self.assertEqual(self.db.execute('SELECT COUNT(*) FROM pending_imports').fetchone()[0], 0)

    def test_single_column_and_manual_selection(self):
        response = self.upload(b'Nome\n"Silva, Ana"\n')
        self.assertEqual(response.status_code, 200)
        self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0'})
        self.assertEqual(self.db.execute('SELECT full_name FROM students').fetchone()[0], 'Silva, Ana')
        response = self.upload(b'Nome;Telefone,Email\nAna;123,ana@example.org\n', separator='semicolon')
        self.assertEqual(response.status_code, 200)

    def test_report_lists_all_skipped_rows_and_downloads_csv(self):
        content = 'Nome,Telefone\n' + ''.join(f'Aluno {i},inválido\n' for i in range(30))
        self.upload(content.encode('utf-8'))
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1'}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('0 aluno(s) adicionado(s) · 30 linha(s) ignorada(s)'.encode(), response.data)
        self.assertIn('Linha 26: telefone inválido'.encode(), response.data)
        self.assertIn(b'primeiras 25 de 30', response.data)
        self.assertNotIn(b'Linha 27:', response.data)
        self.assertNotIn(b'Aluno 24', response.data)
        download = self.client.get('/import/report/download')
        self.assertEqual(download.status_code, 200)
        self.assertIn('attachment', download.headers['Content-Disposition'])
        csv_rows = list(csv.reader(io.StringIO(download.data.decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(csv_rows[-1][0], '31')
        self.assertIn('telefone inválido', csv_rows[-1][1])
        self.assertEqual(download.headers['Cache-Control'], 'no-store')
        self.assertEqual(len(download.data.decode('utf-8-sig').splitlines()), 31)
        other = self.app.test_client().get('/import/report/download')
        self.assertEqual(other.status_code, 302)

    def test_report_shows_missing_and_duplicate_names_and_physical_lines(self):
        content = b'Nome,Telefone\n"Ana\nSilva",123\n,123\n"Ana Silva",123\nBia,abc\n'
        self.upload(content)
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0', 'phone_column': '1'}, follow_redirects=True)
        self.assertIn('1 aluno(s) adicionado(s) · 3 linha(s) ignorada(s)'.encode(), response.data)
        self.assertIn('Linha 4: nome não informado'.encode(), response.data)
        self.assertIn('Linha 5: nome já cadastrado'.encode(), response.data)
        self.assertIn('Linha 6: telefone inválido'.encode(), response.data)
        self.assertEqual(self.db.execute('SELECT full_name FROM students').fetchone()[0], 'Ana Silva')

    def test_xlsx_empty_rows_are_omitted_from_report(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['Nome', 'Telefone'])
        sheet.append(['Ana Silva', None])
        sheet.append(['   ', None])
        sheet.append([None, '123'])
        sheet['A1000'].number_format = '@'
        file = io.BytesIO()
        book.save(file)
        self.assertEqual(self.upload(file.getvalue(), 'alunos.xlsx').status_code, 200)
        response = self.client.post('/import/confirm', data={
            '_csrf_token': 'token', 'name_column': '0', 'phone_column': '1',
        }, follow_redirects=True)
        self.assertIn('1 aluno(s) adicionado(s) · 1 linha(s) ignorada(s)'.encode(), response.data)
        self.assertIn('Linha 4: nome não informado'.encode(), response.data)
        self.assertNotIn(b'Linha 1000:', response.data)

    def test_report_expiration_and_success_without_skipped_rows(self):
        self.upload()
        response = self.client.post('/import/confirm', data={'_csrf_token': 'token', 'name_column': '0'}, follow_redirects=True)
        self.assertIn('Nenhuma linha foi ignorada'.encode(), response.data)
        self.db.execute("UPDATE import_reports SET created_at=datetime('now', '-2 days')")
        self.db.commit()
        self.assertEqual(self.client.get('/import/report').status_code, 302)
        self.assertEqual(self.client.get('/import/report/download').status_code, 302)


if __name__ == '__main__':
    unittest.main()
