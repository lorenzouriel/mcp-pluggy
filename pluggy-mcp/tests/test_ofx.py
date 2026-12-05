"""OFX: unclosed SGML tags, cp1252, comma decimals, and the path that may not escape.

These fixtures were written from the OFX 1.0.2 spec and the quirks Brazilian
exporters are documented to produce. Unlike every other module here, none of it
was measured against a real bank export — see the module docstring of ofx.py.
"""

from __future__ import annotations

import pytest

from pluggy_mcp.ofx import (
    COLUMNS,
    MAX_BYTES,
    OfxError,
    read_statement,
    render_files,
    render_ofx,
    resolve_within,
    statement_files,
)

# OFX 1.x as banks actually write it: a KEY:VALUE header, and leaf tags left
# unclosed. An XML parser rejects this outright.
SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1>
<SONRS>
<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<DTSERVER>20261205120000[-3:BRT]
</SONRS>
</SIGNONMSGSRSV1>
<BANKMSGSRSV1>
<STMTTRNRS>
<TRNUID>1
<STMTRS>
<CURDEF>BRL
<BANKACCTFROM>
<BANKID>0033
<ACCTID>013006789012
<ACCTTYPE>CHECKING
</BANKACCTFROM>
<BANKTRANLIST>
<DTSTART>20261101
<DTEND>20261130
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261105120000[-3:BRT]
<TRNAMT>-123.45
<FITID>A1
<MEMO>PIX ENVIADO ELETROPAULO
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20261110
<TRNAMT>4500.00
<FITID>A2
<NAME>SALARIO
<MEMO>CREDITO EM CONTA
</STMTTRN>
<STMTTRN>
<TRNTYPE>CHECK
<DTPOSTED>20261112
<TRNAMT>-80.00
<FITID>A3
<CHECKNUM>000912
<MEMO>CHEQUE
</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL>
<BALAMT>4296.55
<DTASOF>20261130
</LEDGERBAL>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
"""

# A credit-card statement, which uses CCSTMTRS and CCACCTFROM.
CARD = """OFXHEADER:100
DATA:OFXSGML
VERSION:102

<OFX>
<CREDITCARDMSGSRSV1>
<CCSTMTTRNRS>
<CCSTMTRS>
<CURDEF>BRL
<CCACCTFROM>
<ACCTID>5432109876541234
</CCACCTFROM>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261103
<TRNAMT>-45,90
<FITID>C1
<MEMO>PADARIA
</STMTTRN>
</BANKTRANLIST>
</CCSTMTRS>
</CCSTMTTRNRS>
</CREDITCARDMSGSRSV1>
</OFX>
"""

# OFX 2.x: real XML, processing instructions instead of a KEY:VALUE header.
XML = """<?xml version="1.0" encoding="UTF-8"?>
<?OFX OFXHEADER="200" VERSION="211" SECURITY="NONE"?>
<OFX>
  <BANKMSGSRSV1>
    <STMTTRNRS>
      <STMTRS>
        <CURDEF>BRL</CURDEF>
        <BANKACCTFROM><ACCTID>9999</ACCTID></BANKACCTFROM>
        <BANKTRANLIST>
          <STMTTRN>
            <TRNTYPE>DEBIT</TRNTYPE>
            <DTPOSTED>20261201</DTPOSTED>
            <TRNAMT>-10.00</TRNAMT>
            <FITID>X1</FITID>
            <MEMO>ASSINATURA</MEMO>
          </STMTTRN>
        </BANKTRANLIST>
      </STMTRS>
    </STMTTRNRS>
  </BANKMSGSRSV1>
</OFX>
"""


def _write(tmp_path, name: str, text: str, encoding: str = "utf-8"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def _read(tmp_path, text: str = SGML, *, name="x.ofx", encoding="utf-8", max_rows=800):
    return read_statement(_write(tmp_path, name, text, encoding), max_rows=max_rows)


class TestTheSgmlGrammar:
    def test_unclosed_leaf_tags_parse(self, tmp_path) -> None:
        """OFX 1.x leaves leaves open, so this is not XML and must not need to be."""
        statement = _read(tmp_path)

        assert len(statement.transactions) == 3

    def test_real_xml_parses_by_the_same_path(self, tmp_path) -> None:
        statement = _read(tmp_path, XML)

        assert len(statement.transactions) == 1
        assert statement.transactions[0].description == "ASSINATURA"

    def test_the_header_is_read_but_the_encoding_it_declares_is_not_trusted(
        self, tmp_path
    ) -> None:
        """ENCODING:USASCII with CHARSET:1252 means cp1252, so what decodes wins."""
        text = SGML.replace("PIX ENVIADO ELETROPAULO", "TRANSFERÊNCIA ENVIADA")

        statement = _read(tmp_path, text, encoding="cp1252")

        assert statement.encoding == "cp1252"
        assert statement.version == "102"
        assert any("TRANSFERÊNCIA" in t.description for t in statement.transactions)

    def test_a_utf8_file_is_not_mangled_by_the_cp1252_fallback(self, tmp_path) -> None:
        """cp1252 decodes any byte, so trying it first would corrupt this silently."""
        text = SGML.replace("PIX ENVIADO ELETROPAULO", "TRANSFERÊNCIA ENVIADA")

        statement = _read(tmp_path, text, encoding="utf-8")

        assert statement.encoding == "utf-8"
        assert any("TRANSFERÊNCIA" in t.description for t in statement.transactions)

    def test_a_byte_order_mark_is_stripped_without_renaming_the_encoding(
        self, tmp_path
    ) -> None:
        """utf-8-sig would also match a BOM-less file and misreport it in the footer."""
        statement = _read(tmp_path, SGML, encoding="utf-8-sig")

        assert statement.encoding == "utf-8"
        assert len(statement.transactions) == 3

    def test_balances_outside_the_transaction_list_are_not_read_as_transactions(
        self, tmp_path
    ) -> None:
        """LEDGERBAL carries a BALAMT, not a TRNAMT, and must not become a row."""
        statement = _read(tmp_path)

        assert all(t.amount != 4296.55 for t in statement.transactions)

    def test_the_declared_period_is_kept(self, tmp_path) -> None:
        statement = _read(tmp_path)

        assert statement.start == "2026-11-01"
        assert statement.end == "2026-11-30"


class TestAmountsAndDates:
    def test_a_comma_decimal_is_parsed(self, tmp_path) -> None:
        """Against the spec, and written by real exporters."""
        statement = _read(tmp_path, CARD)

        assert statement.transactions[0].amount == 45.90

    def test_a_thousands_dot_with_a_comma_decimal_is_parsed(self, tmp_path) -> None:
        statement = _read(tmp_path, SGML.replace("<TRNAMT>-123.45", "<TRNAMT>-1.234,56"))

        assert any(t.amount == 1234.56 for t in statement.transactions)

    def test_a_timestamp_with_a_timezone_is_cut_to_the_day_not_shifted(
        self, tmp_path
    ) -> None:
        """Applying the offset would move rows across days the bank did not move."""
        statement = _read(tmp_path)

        assert any(t.date == "2026-11-05" for t in statement.transactions)

    def test_a_bare_date_parses_too(self, tmp_path) -> None:
        statement = _read(tmp_path)

        assert any(t.date == "2026-11-10" for t in statement.transactions)

    def test_a_record_with_no_amount_is_skipped_and_counted(self, tmp_path) -> None:
        text = SGML.replace("<TRNAMT>-80.00", "<TRNAMT>")

        statement = _read(tmp_path, text)

        assert len(statement.transactions) == 2
        assert statement.skipped == 1
        assert "carried no readable amount" in render_ofx(statement)

    def test_an_unparseable_amount_is_skipped_rather_than_read_as_zero(
        self, tmp_path
    ) -> None:
        statement = _read(tmp_path, SGML.replace("<TRNAMT>-80.00", "<TRNAMT>n/a"))

        assert statement.skipped == 1


class TestDirection:
    def test_amount_is_a_magnitude_and_flow_carries_the_sign(self, tmp_path) -> None:
        """As in list_transactions (§10), so spending sums the same way everywhere."""
        statement = _read(tmp_path)
        by_id = {t.fitid: t for t in statement.transactions}

        assert by_id["A1"].amount == 123.45 and by_id["A1"].flow == "out"
        assert by_id["A2"].amount == 4500.00 and by_id["A2"].flow == "in"

    def test_no_negative_amount_is_ever_printed(self, tmp_path) -> None:
        out = render_ofx(_read(tmp_path))

        assert "\t-123.45\t" not in out
        assert "-" not in [line.split("\t")[3] for line in out.splitlines()[1:4]]

    def test_a_trntype_disagreeing_with_the_sign_is_flagged_not_reinterpreted(
        self, tmp_path
    ) -> None:
        """A DEBIT with a positive amount means an unmeasured sign convention."""
        text = SGML.replace("<TRNAMT>-123.45", "<TRNAMT>123.45")

        statement = _read(tmp_path, text)
        row = next(t for t in statement.transactions if t.fitid == "A1")

        assert row.contested
        assert row.flow == "in", "the sign decides; the label does not override it"

    def test_the_disagreement_warning_leads_the_output(self, tmp_path) -> None:
        text = SGML.replace("<TRNAMT>-123.45", "<TRNAMT>123.45")

        out = render_ofx(_read(tmp_path, text))

        assert out.startswith("WARNING: 1 transaction(s) have a TRNTYPE that disagrees")
        assert "may be inverted" in out

    def test_an_agreeing_file_raises_no_warning(self, tmp_path) -> None:
        assert "disagrees" not in render_ofx(_read(tmp_path))

    def test_an_unknown_trntype_is_not_treated_as_a_disagreement(self, tmp_path) -> None:
        statement = _read(tmp_path, SGML.replace("<TRNTYPE>DEBIT", "<TRNTYPE>SOMETHINGNEW"))

        assert not any(t.contested for t in statement.transactions)


class TestAccounts:
    def test_a_bank_account_is_labelled_by_its_last_four_digits(self, tmp_path) -> None:
        """The ACCTID is an account number, so the whole of it is not printed."""
        statement = _read(tmp_path)

        assert statement.accounts == ["acct ...9012"]
        assert "013006789012" not in render_ofx(statement)

    def test_a_credit_card_statement_is_labelled_as_a_card(self, tmp_path) -> None:
        statement = _read(tmp_path, CARD)

        assert statement.accounts == ["card ...1234"]
        assert "5432109876541234" not in render_ofx(statement)


class TestRender:
    def test_the_header_names_every_column(self, tmp_path) -> None:
        out = render_ofx(_read(tmp_path))

        assert out.splitlines()[0].split("\t")[: len(COLUMNS)] == list(COLUMNS)

    def test_the_newest_transaction_comes_first(self, tmp_path) -> None:
        statement = _read(tmp_path)

        assert [t.fitid for t in statement.transactions] == ["A3", "A2", "A1"]

    def test_check_numbers_appear_only_when_a_row_carries_one(self, tmp_path) -> None:
        with_check = render_ofx(_read(tmp_path)).splitlines()[0]
        without = render_ofx(
            _read(tmp_path, SGML.replace("<CHECKNUM>000912", ""))
        ).splitlines()[0]

        assert "check_no" in with_check
        assert "check_no" not in without

    def test_ids_are_omitted_unless_asked_for(self, tmp_path) -> None:
        statement = _read(tmp_path)

        assert "fitid" not in render_ofx(statement).splitlines()[0]
        assert "fitid" in render_ofx(statement, show_ids=True).splitlines()[0]

    def test_the_footer_warns_against_double_counting_with_the_api(self, tmp_path) -> None:
        footer = render_ofx(_read(tmp_path)).split("\n\n")[-1]

        assert "must not be counted twice" in footer

    def test_the_footer_names_the_encoding_it_actually_used(self, tmp_path) -> None:
        footer = render_ofx(_read(tmp_path)).split("\n\n")[-1]

        assert "Decoded as utf-8" in footer

    def test_truncation_leads_with_the_real_count(self, tmp_path) -> None:
        out = render_ofx(_read(tmp_path, max_rows=2))

        assert out.startswith("WARNING: TRUNCATED. 2 of 3 transactions are shown")

    def test_mixed_currencies_are_flagged(self, tmp_path) -> None:
        text = SGML.replace("<MEMO>CREDITO EM CONTA", "<CURRENCY>USD\n<MEMO>CREDITO")

        out = render_ofx(_read(tmp_path, text))

        assert "USD" in out

    def test_a_statement_with_no_transactions_says_what_that_may_mean(
        self, tmp_path
    ) -> None:
        text = SGML.split("<STMTTRN>")[0] + "</BANKTRANLIST></STMTRS></OFX>"

        out = render_ofx(_read(tmp_path, text))

        assert "reported no transactions" in out


class TestWhatItMayRead:
    """The only filesystem access in this server, so the fence is the design."""

    def test_a_name_that_climbs_out_of_the_directory_is_refused(self, tmp_path) -> None:
        outside = tmp_path / "secret.ofx"
        outside.write_text("x")
        inside = tmp_path / "statements"
        inside.mkdir()

        with pytest.raises(OfxError, match="outside the statements directory"):
            resolve_within(inside, "../secret.ofx")

    def test_an_absolute_path_is_refused(self, tmp_path) -> None:
        inside = tmp_path / "statements"
        inside.mkdir()

        with pytest.raises(OfxError, match="outside the statements directory"):
            resolve_within(inside, "/etc/passwd")

    def test_a_symlink_pointing_out_of_the_directory_is_refused(self, tmp_path) -> None:
        """Both sides are resolved, so a link is not followed out of the fence."""
        outside = tmp_path / "elsewhere.ofx"
        outside.write_text("x")
        inside = tmp_path / "statements"
        inside.mkdir()
        (inside / "link.ofx").symlink_to(outside)

        with pytest.raises(OfxError, match="outside the statements directory"):
            resolve_within(inside, "link.ofx")

    def test_any_other_extension_is_refused(self, tmp_path) -> None:
        (tmp_path / "notes.txt").write_text("x")

        with pytest.raises(OfxError, match="not an OFX statement"):
            resolve_within(tmp_path, "notes.txt")

    def test_a_dotenv_is_refused_by_the_extension_check(self, tmp_path) -> None:
        """The file this project most deliberately keeps unreadable."""
        (tmp_path / "secrets").write_text("PLUGGY_CLIENT_SECRET=x")

        with pytest.raises(OfxError, match="not an OFX statement"):
            resolve_within(tmp_path, "secrets")

    def test_an_empty_name_asks_for_one_instead_of_reading_the_directory(
        self, tmp_path
    ) -> None:
        with pytest.raises(OfxError, match="give the name of a statement file"):
            resolve_within(tmp_path, "   ")

    def test_a_missing_file_says_so(self, tmp_path) -> None:
        with pytest.raises(OfxError, match="not a file"):
            resolve_within(tmp_path, "absent.ofx")

    def test_a_file_past_the_size_cap_is_refused_unread(self, tmp_path) -> None:
        big = tmp_path / "big.ofx"
        big.write_bytes(b"")
        import os

        with open(big, "wb") as handle:
            handle.truncate(MAX_BYTES + 1)

        with pytest.raises(OfxError, match="past the"):
            resolve_within(tmp_path, "big.ofx")
        assert os.path.getsize(big) == MAX_BYTES + 1

    def test_a_name_inside_the_directory_resolves(self, tmp_path) -> None:
        (tmp_path / "nov.ofx").write_text("x")

        assert resolve_within(tmp_path, "nov.ofx") == (tmp_path / "nov.ofx").resolve()

    def test_a_qfx_file_resolves_too(self, tmp_path) -> None:
        (tmp_path / "nov.QFX").write_text("x")

        assert resolve_within(tmp_path, "nov.QFX").name == "nov.QFX"


class TestWhatItReportsAsAvailable:
    def test_only_ofx_and_qfx_files_are_listed(self, tmp_path) -> None:
        for name in ("a.ofx", "b.QFX", "c.txt", "d.csv"):
            (tmp_path / name).write_text("x")
        (tmp_path / "sub").mkdir()

        assert sorted(p.name for p in statement_files(tmp_path)) == ["a.ofx", "b.QFX"]

    def test_a_missing_directory_lists_nothing_rather_than_raising(self, tmp_path) -> None:
        assert statement_files(tmp_path / "absent") == []

    def test_an_empty_directory_says_where_to_put_a_file(self, tmp_path) -> None:
        out = render_files(tmp_path, [])

        assert "No OFX statement in" in out
        assert str(tmp_path) in out

    def test_the_listing_names_each_file_with_its_size(self, tmp_path) -> None:
        (tmp_path / "nov.ofx").write_text(SGML)

        out = render_files(tmp_path, statement_files(tmp_path))

        assert "nov.ofx" in out
        assert out.splitlines()[2].split("\t") == ["file", "size_kb", "modified"]


class TestNotAnOfxFile:
    def test_a_file_without_an_ofx_element_is_refused(self, tmp_path) -> None:
        """So a renamed file cannot have its contents echoed back as a statement."""
        path = _write(tmp_path, "fake.ofx", "PLUGGY_CLIENT_SECRET=hunter2\n")

        with pytest.raises(OfxError, match="no <OFX> element"):
            read_statement(path, max_rows=800)

    def test_the_refusal_does_not_quote_the_content(self, tmp_path) -> None:
        path = _write(tmp_path, "fake.ofx", "PLUGGY_CLIENT_SECRET=hunter2\n")

        with pytest.raises(OfxError) as caught:
            read_statement(path, max_rows=800)

        assert "hunter2" not in str(caught.value)

    def test_an_empty_file_is_refused(self, tmp_path) -> None:
        path = _write(tmp_path, "empty.ofx", "   \n")

        with pytest.raises(OfxError, match="is empty"):
            read_statement(path, max_rows=800)

    def test_binary_that_decodes_as_nothing_is_refused(self, tmp_path) -> None:
        path = tmp_path / "bin.ofx"
        path.write_bytes(b"\xff\xfe\x00\x00" * 8)

        with pytest.raises(OfxError):
            read_statement(path, max_rows=800)
