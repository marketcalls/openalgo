"""Word, Excel and zip attachments read into a turn as text."""

from __future__ import annotations

import base64
import io
import zipfile

import pytest

from services.agent import attachments, documents

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PROLOG = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def archive(parts: dict[str, str | bytes], *, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as zipped:
        for name, body in parts.items():
            zipped.writestr(name, body)
    return buffer.getvalue()


def flag_encrypted(data: bytes) -> bytes:
    """Set the encrypted bit on every member, which ``zipfile`` will not write."""
    patched = bytearray(data)
    end = data.rindex(b"PK\x05\x06")
    at = int.from_bytes(data[end + 16 : end + 20], "little")
    while data[at : at + 4] == b"PK\x01\x02":
        patched[at + 8] |= 0x1
        patched[int.from_bytes(data[at + 42 : at + 46], "little") + 6] |= 0x1
        lengths = (int.from_bytes(data[at + o : at + o + 2], "little") for o in (28, 30, 32))
        at += 46 + sum(lengths)
    return bytes(patched)


def docx(body: str) -> bytes:
    document = f"{PROLOG}<w:document {W}><w:body>{body}</w:body></w:document>"
    return archive({"[Content_Types].xml": "<Types/>", "word/document.xml": document})


def para(*runs: str) -> str:
    return "<w:p>" + "".join(f"<w:r><w:t>{run}</w:t></w:r>" for run in runs) + "</w:p>"


def xlsx(sheets: dict[str, str], *, strings: tuple[str, ...] = (), date1904: bool = False) -> bytes:
    workbook_pr = '<workbookPr date1904="1"/>' if date1904 else ""
    listed = "".join(
        f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>'
        for index, name in enumerate(sheets, start=1)
    )
    relations = "".join(
        f'<Relationship Id="rId{index}" Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    shared = "".join(f"<si><t>{text}</t></si>" for text in strings)
    styles = (
        f'{PROLOG}<styleSheet {S}><numFmts><numFmt numFmtId="164" formatCode="dd/mm/yyyy hh:mm"/>'
        '</numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/>'
        '<xf numFmtId="4"/></cellXfs></styleSheet>'
    )
    parts: dict[str, str | bytes] = {
        "xl/workbook.xml": f"{PROLOG}<workbook {S} {R}>{workbook_pr}<sheets>{listed}</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f"{PROLOG}<Relationships>{relations}</Relationships>",
        "xl/sharedStrings.xml": f"{PROLOG}<sst {S}>{shared}</sst>",
        "xl/styles.xml": styles,
    }
    for index, rows in enumerate(sheets.values(), start=1):
        parts[f"xl/worksheets/sheet{index}.xml"] = (
            f"{PROLOG}<worksheet {S}><sheetData>{rows}</sheetData></worksheet>"
        )
    return archive(parts)


def attach(data: bytes, *, name: str = "file", mime: str = "") -> dict:
    return {"name": name, "mime": mime, "data": base64.b64encode(data).decode()}


class TestWord:
    def test_paragraphs_tabs_breaks_and_table_rows_read_in_order(self):
        body = (
            para("Contract note")
            + "<w:p><w:r><w:t>Trade date</w:t><w:tab/><w:t>05-12-2026</w:t></w:r></w:p>"
            + "<w:p/><w:p/>"
            + "<w:tbl><w:tr><w:tc>"
            + para("Symbol")
            + "</w:tc><w:tc>"
            + para("Qty")
            + "</w:tc></w:tr><w:tr><w:tc>"
            + para("SBIN")
            + "</w:tc><w:tc>"
            + para("10")
            + "</w:tc></w:tr></w:tbl>"
            + "<w:p><w:r><w:t>Line one</w:t><w:br/><w:t>line two</w:t></w:r></w:p>"
            + "<w:p><w:r><w:t>kept</w:t><w:delText>struck</w:delText></w:r></w:p>"
        )

        read = documents.read(docx(body), 10_000)

        assert read.mime == documents.MIME_DOCX
        assert read.text == (
            "Contract note\nTrade date\t05-12-2026\n\nSymbol | Qty\nSBIN | 10\nLine one\nline two\nkept\n"
        )
        assert read.truncated is False

    def test_text_past_the_limit_is_cut_and_says_so(self):
        read = documents.read(docx(para("x" * 500)), 100)

        assert read.text == "x" * 100 and read.truncated is True

    def test_tab_stops_are_not_tabs_and_a_text_box_fallback_is_not_repeated(self):
        body = (
            '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
            "<w:r><w:t>Order</w:t></w:r>"
            "<mc:AlternateContent><mc:Choice>"
            + "<w:r><w:t> boxed</w:t></w:r>"
            + "</mc:Choice><mc:Fallback>"
            + "<w:r><w:t> boxed</w:t></w:r>"
            + "</mc:Fallback></mc:AlternateContent></w:p>"
        )
        body = body.replace(
            "<mc:AlternateContent>",
            '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">',
        )

        assert documents.read(docx(body), 1_000).text == "Order boxed\n"

    def test_a_huge_table_row_stops_at_the_limit_before_it_ends(self):
        cells = "".join(f"<w:tc>{para('c' * 50)}</w:tc>" for _ in range(2_000))

        read = documents.read(docx(f"<w:tbl><w:tr>{cells}</w:tr></w:tbl>"), 300)

        assert len(read.text) == 300 and read.truncated is True
        assert read.text.startswith("c" * 50 + " | " + "c" * 50)


class TestExcel:
    def test_every_sheet_reads_as_csv_with_strings_dates_and_gaps(self):
        rows = (
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
            '<row r="2"><c r="A2" s="1"><v>46361</v></c><c r="B2" s="2"><v>46361.5</v></c>'
            '<c r="C2" s="3"><v>24450.5</v></c></row>'
            '<row r="3"><c r="A3" t="b"><v>1</v></c><c r="B3" t="inlineStr"><is><t>a, b</t></is></c>'
            '<c r="C3" t="e"><v>#DIV/0!</v></c></row>'
            '<row r="4"><c r="A4" s="1"/></row>'
        )

        read = documents.read(
            xlsx(
                {"Trades": rows, "Notes": '<row r="1"><c r="A1" t="s"><v>2</v></c></row>'},
                strings=("Symbol", "Price", "Done"),
            ),
            10_000,
        )

        assert read.mime == documents.MIME_XLSX
        assert read.text == (
            "Sheet: Trades\n"
            "Symbol,,Price\n"
            "2026-12-05,2026-12-05 12:00:00,24450.5\n"
            'TRUE,"a, b",#DIV/0!\n'
            "\nSheet: Notes\n"
            "Done\n"
        )

    def test_the_1904_date_system_is_followed(self):
        rows = '<row r="1"><c r="A1" s="1"><v>0</v></c></row>'

        read = documents.read(xlsx({"S": rows}, date1904=True), 1_000)

        assert read.text == "Sheet: S\n1904-01-01\n"

    def test_a_long_sheet_stops_at_the_limit(self):
        rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 5000))

        read = documents.read(xlsx({"Log": rows}), 200)

        assert len(read.text) == 200 and read.truncated is True
        assert read.text.startswith("Sheet: Log\n1\n2\n3\n")

    def test_a_cell_past_the_last_column_is_skipped(self):
        rows = '<row r="1"><c r="A1"><v>1</v></c><c r="ZZZZZZZZ1"><v>2</v></c><c r="XFE1"><v>3</v></c></row>'

        read = documents.read(xlsx({"S": rows}), 100_000)

        assert read.text == "Sheet: S\n1,2\n"

    def test_a_wide_row_of_long_strings_stops_at_the_limit(self):
        cells = "".join(f'<c r="{chr(65 + n)}1" t="s"><v>0</v></c>' for n in range(26))

        read = documents.read(
            xlsx({"S": f'<row r="1">{cells}</row>'}, strings=("s" * 5_000,)), 12_000
        )

        assert len(read.text) == 12_000 and read.truncated is True

    def test_reading_stops_at_the_first_cell_whose_string_was_not_kept(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_SHARED_STRINGS", 2)
        rows = "".join(
            f'<row r="{n + 1}"><c r="A{n + 1}" t="s"><v>{n}</v></c></row>' for n in range(4)
        )

        read = documents.read(xlsx({"S": rows}, strings=("a", "b", "c", "d")), 1_000)

        assert read.text == "Sheet: S\na\nb\n" and read.truncated is True


class TestZip:
    def test_lists_members_and_shows_small_text_ones(self):
        data = archive(
            {
                "trades/dec.csv": "symbol,qty\nSBIN,10\n",
                "chart.png": b"\x89PNG\r\n\x1a\n\x00\x00",
                "big.txt": "y" * (documents.MAX_INLINE_MEMBER_BYTES + 1),
                "bad\x07name.txt": "ok",
            }
        )

        read = documents.read(data, 100_000)

        assert read.mime == documents.MIME_ZIP
        assert read.text.startswith("A zip archive of 4 files:\n- trades/dec.csv (19 bytes)\n")
        assert "--- trades/dec.csv ---\nsymbol,qty\nSBIN,10\n" in read.text
        assert "--- chart.png ---" not in read.text
        assert "--- big.txt ---" not in read.text
        assert "bad?name.txt" in read.text and "\x07" not in read.text

    def test_a_long_listing_names_how_many_more(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_LISTED", 2)

        read = documents.read(archive({f"f{n}.bin": b"\x00" for n in range(5)}), 10_000)

        assert "- and 3 more\n" in read.text


class TestRefusals:
    def test_a_member_that_unpacks_past_its_cap_is_refused(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_MEMBER_BYTES", 100_000)

        with pytest.raises(documents.DocumentError, match="unpacks to more than"):
            documents.read(docx(para("z" * 200_000)), 1_000_000)

    def test_everything_unpacked_together_is_capped(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_UNPACKED_BYTES", 50_000)
        rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 4000))

        with pytest.raises(documents.DocumentError, match="unpacks to more than"):
            documents.read(xlsx({"Log": rows}), 10_000_000)

    def test_too_many_members_is_refused(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_MEMBERS", 3)

        with pytest.raises(documents.DocumentError, match="more than 3 files"):
            documents.read(archive({f"f{n}": "x" for n in range(4)}), 1_000)

    def test_a_password_protected_document_is_refused(self):
        data = flag_encrypted(archive({"word/document.xml": f"{PROLOG}<w:document {W}/>"}))

        with pytest.raises(documents.DocumentError, match="password-protected"):
            documents.read(data, 1_000)

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
    def test_a_doctype_or_entity_is_refused_in_any_encoding(self, encoding):
        xml = (
            f'<?xml version="1.0" encoding="{encoding}"?>'
            '<!DOCTYPE d [<!ENTITY a "aaaa">]>'
            f"<w:document {W}><w:body>{para('&a;')}</w:body></w:document>"
        )
        data = archive({"word/document.xml": xml.encode(encoding)})

        with pytest.raises(documents.DocumentError, match="DOCTYPE or entity"):
            documents.read(data, 1_000)

    def test_a_damaged_part_is_refused(self):
        with pytest.raises(documents.DocumentError, match="is damaged"):
            documents.read(archive({"word/document.xml": "<w:document"}), 1_000)

    def test_bytes_that_only_start_like_a_zip_are_refused(self):
        with pytest.raises(documents.DocumentError, match="not a readable"):
            documents.read(documents.ZIP_SIGNATURE + b"\x00" * 64, 1_000)

    def test_a_part_in_another_compression_is_refused(self):
        data = archive(
            {"word/document.xml": f"{PROLOG}<w:document {W}/>"}, method=zipfile.ZIP_BZIP2
        )

        with pytest.raises(documents.DocumentError, match="compression OpenAlgo does not read"):
            documents.read(data, 1_000)

    def test_a_zip_member_in_another_compression_is_listed_but_not_shown(self):
        read = documents.read(archive({"a.txt": "hello"}, method=zipfile.ZIP_BZIP2), 1_000)

        assert read.text == "A zip archive of 1 file:\n- a.txt (5 bytes)\n"


class TestAttachments:
    def test_a_word_file_is_a_document_with_its_text_and_no_bytes(self):
        (item,) = attachments.parse_attachments(
            [attach(docx(para("Net 1,240.50")), name="note.docx", mime=documents.MIME_DOCX)]
        )

        assert (item.kind, item.mime, item.text, item.data) == (
            "document",
            documents.MIME_DOCX,
            "Net 1,240.50\n",
            b"",
        )
        assert attachments.stored_metadata([item])[0]["kind"] == "document"
        block = attachments.prompt_block([item])
        assert "note.docx" in block and "Net 1,240.50" in block and "read=" not in block

    @pytest.mark.parametrize(
        "declared", ["", "application/zip", "application/x-zip-compressed", documents.MIME_DOCX]
    )
    def test_a_word_file_may_be_declared_as_itself_or_a_zip(self, declared):
        (item,) = attachments.parse_attachments([attach(docx(para("a")), mime=declared)])

        assert item.mime == documents.MIME_DOCX

    @pytest.mark.parametrize("declared", [documents.MIME_XLSX, "application/pdf", "text/plain"])
    def test_a_word_file_declared_as_something_else_is_refused(self, declared):
        with pytest.raises(attachments.AttachmentError, match="Send the file with its real type"):
            attachments.parse_attachments([attach(docx(para("a")), mime=declared)])

    def test_a_cut_document_says_so_in_its_block_and_its_record(self):
        long = para("w" * (attachments.MAX_TEXT_CHARS + 10))
        (item,) = attachments.parse_attachments([attach(docx(long), name="long.docx")])

        assert item.truncated is True and len(item.text) == attachments.MAX_TEXT_CHARS
        assert attachments.stored_metadata([item])[0]["truncated"] is True
        assert f'read="the first {attachments.MAX_TEXT_CHARS} characters"' in (
            attachments.prompt_block([item])
        )

    def test_a_refused_document_names_the_file(self):
        bad = archive({"word/document.xml": "<w:document"})

        with pytest.raises(attachments.AttachmentError, match=r"^broken\.docx is damaged"):
            attachments.parse_attachments([attach(bad, name="broken.docx")])

    def test_a_refused_file_is_told_that_a_pdf_is_supported(self):
        with pytest.raises(attachments.AttachmentError, match="a PDF, a text file, or a Word"):
            attachments.parse_attachments([attach(b"Rar!\x1a\x07" + b"0" * 40, name="a.rar")])

    def test_a_document_counts_as_text_for_the_message(self):
        files = attachments.parse_attachments(
            [attach(xlsx({"S": '<row r="1"><c r="A1"><v>7</v></c></row>'}))]
        )

        assert attachments.with_text_files("Sum it", files).startswith("Sum it\n\n<attachment")
        assert attachments.has_image(files) is False

    def test_a_macro_enabled_workbook_may_say_so(self):
        workbook = xlsx({"S": '<row r="1"><c r="A1"><v>7</v></c></row>'})

        (item,) = attachments.parse_attachments(
            [attach(workbook, mime="application/vnd.ms-excel.sheet.macroEnabled.12")]
        )

        assert item.mime == documents.MIME_XLSX

    def test_an_old_or_password_protected_office_file_is_told_how_to_save_it(self):
        ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64

        with pytest.raises(attachments.AttachmentError, match=r"Save it as \.docx or \.xlsx"):
            attachments.parse_attachments([attach(ole, name="ledger.xls")])

    def test_a_document_cut_early_says_how_much_was_read(self, monkeypatch):
        monkeypatch.setattr(documents, "MAX_SHARED_STRINGS", 1)
        rows = "".join(
            f'<row r="{n + 1}"><c r="A{n + 1}" t="s"><v>{n}</v></c></row>' for n in range(2)
        )

        (item,) = attachments.parse_attachments([attach(xlsx({"S": rows}, strings=("a", "b")))])

        assert item.text == "Sheet: S\na\n"
        assert 'read="the first 11 characters"' in attachments.prompt_block([item])
