"""Vote extraction (stage C): the parser, and storing what it finds."""

import pytest

from ingest import pipeline, votes


JA_LIST = (
    "Ja-röst avger:\n"
    "Erik Pelling (S), Tobias Smedberg (V), Caitlin Mc Evoy (S), Asal\n"
    "Gohari (S), Karin Karelius (V) och Susanne Engström (MP)."
)
NEJ_LIST = "Nej-röster avger:\nTherez Almerfors (M) och Kent Kumpula (SD)."


def test_parses_labeled_lists():
    parsed = votes.parse_markdown(f"Reservationer Moderaterna (M) reserverar sig.\nOmröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}")
    assert len(parsed) == 1
    vote = parsed[0]
    assert vote.has_details
    assert [r.stance for r in vote.records] == ["ja"] * 6 + ["nej"] * 2
    assert vote.records[0].member_name == "Erik Pelling"
    assert vote.records[2].member_name == "Caitlin Mc Evoy"  # line break inside list
    assert vote.records[3].member_name == "Asal Gohari"  # name split by line break
    assert vote.records[5].member_name == "Susanne Engström"  # " och" lead-in
    assert vote.records[6].member_name == "Therez Almerfors"
    assert vote.records[7].party_code == "SD"
    # Narrative before/after the lists must not leak in as voters.
    assert "Moderaterna" not in [r.member_name for r in vote.records]


def test_unknown_party_code_and_absent_list():
    text = f"Omröstningsdetaljer\n{JA_LIST}\nFrånvarande:\nStefan Hanna (UP) och Lina Hamberg (UP)."
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    assert parsed[0].has_details
    assert [r.party_code for r in parsed[0].records][-2:] == ["UP", "UP"]
    assert [r.stance for r in parsed[0].records][-2:] == ["franvarande", "franvarande"]


def test_page_noise_between_lists_does_not_break_parsing():
    text = (
        "Omröstningsdetaljer\nJa-röst avger:\nErik Pelling (S), Kent\n"
        "Sida 27 (73) Protokoll 2025-02-24\nKumpula (SD) och Annika Jonsson (KD)."
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    ja = [r for r in parsed[0].records if r.stance == "ja"]
    assert [(r.member_name, r.party_code) for r in ja] == [
        ("Erik Pelling", "S"),
        ("Kent Kumpula", "SD"),
        ("Annika Jonsson", "KD"),
    ]


def test_merged_page_header_does_not_eat_the_block():
    # A page header merged into the line that carries the marker; stripping the
    # header must not eat the block too.
    text = (
        "Sida 26 (73) Protokoll 2025-02-24 Ordföranden finner att motionen avslås. "
        "Omröstningsdetaljer\nJa-röst avger:\nErik Pelling (S) och Tobias Smedberg (V)."
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    assert [r.member_name for r in parsed[0].records] == ["Erik Pelling", "Tobias Smedberg"]


def test_tally_only_vote_without_name_lists():
    text = (
        "Omröstning begärs och genomförs.\n"
        "Kommunfullmäktige godkänner följande omröstningsproposition:\n"
        "Rösta Ja för att avslå tilläggsyrkandet, rösta Nej för att bifalla tilläggsyrkandet.\n"
        "Med 39 ja-röster mot 40 nej-röster beslutades avslag."
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    vote = parsed[0]
    assert not vote.has_details
    assert vote.tally_yes == 39 and vote.tally_no == 40
    assert "Rösta Ja för att avslå" in vote.proposition
    assert vote.outcome_text.startswith("Med 39 ja-röster")
    assert vote.records_match_tally is None


def test_unmatched_gap_tally_stands_alone():
    # The tally (2/1) does not match the named lists (6 ja / 2 nej), so it is
    # not attached to the block: two honest rows instead of a false pairing.
    text = (
        "Rösta Ja för avslag, rösta Nej för bifall.\n"
        "Med 2 ja-röster mot 1 nej-röster beslutades avslag.\n"
        "Omröstningsdetaljer\n"
        f"{JA_LIST}\n"
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 2
    standalone, block = parsed
    assert block.has_details and standalone.tally_yes == 2
    assert block.tally_yes is None
    assert block.records_match_tally is None


def test_matching_tally_verifies():
    text = (
        "Med 2 ja-röster mot 1 nej-röster beslutades avslag.\n"
        "Omröstningsdetaljer\n"
        "Ja-röst avger:\nErik Pelling (S) och Tobias Smedberg (V).\n"
        "Nej-röst avger:\nTherez Almerfors (M).\n"
    )
    parsed = votes.parse_markdown(text)
    vote = parsed[0]
    assert vote.has_details
    assert vote.records_match_tally is True


@pytest.mark.parametrize("sentence, expected", [
    ("Med 39 ja-röster mot 40 nej-röster finner", (39, 40, None)),
    ("Med 44 ja-röster, 29 nej-röster och 8 som avstår finner", (44, 29, 8)),
    ("Med 52 ja-röster och 29 nej-röster finner", (52, 29, None)),
    ("Med 79 ja-röster och 2 ledamöter som avstår från att rösta finner", (79, 0, 2)),
    ("Med 41 ja-röster, en frånvarande ledamot och 39 ledamöter som avstår finner", (41, 0, 39)),
    ("Med 44 ja-röster mot 35 nej-röster, en ledamot frånvarande och en som avstår finner", (44, 35, 1)),
    ("Med 41 ja-röster mot 40 ja-röster finner", (41, 40, None)),
])
def test_tally_wordings(sentence, expected):
    [vote] = votes.parse_markdown(f"{sentence} ordföranden att kommunfullmäktige bifaller förslaget.")
    assert (vote.tally_yes, vote.tally_no, vote.tally_abstain) == expected


def _names(count, party="S"):
    return [f"Anna {chr(65 + i)}lund ({party})" for i in range(count)]


def test_list_survives_missing_party_comma_and_page_header():
    text = (
        "Omröstningsdetaljer Ja-röst avger: Erik Pelling (S), Kent Kumpula (SD), Lina Hamberg (UP). "
        "Omröstningsdetaljer Ja-röst avger: Erik Pelling, 2026-04-27 Kent Kumpula (SD) Lina Hamberg (UP), "
        "Evelina Kommunfullmäktige Datum: Protokoll 2026-04-27 Solem (KD) och Lina Hamberg "
        "Nej-röst avger: Kent Kumpula (SD) Yrkanden Erik Pelling (S), Lina Hamberg (UP) yrkar bifall."
    )
    records = [(r.member_name, r.party_code, r.stance) for r in votes.parse_markdown(text)[1].records]
    assert records == [
        ("Erik Pelling", "S", "ja"), ("Kent Kumpula", "SD", "ja"), ("Lina Hamberg", "UP", "ja"),
        ("Evelina Solem", "KD", "ja"), ("Lina Hamberg", "UP", "ja"), ("Kent Kumpula", "SD", "nej"),
    ]


def test_long_list_missing_one_name_is_the_same_vote():
    text = (
        "Med 21 ja-röster mot 1 nej-röster finner ordföranden bifall. Omröstningsdetaljer "
        f"Ja-röst avger: {', '.join(_names(20))}. Nej-röst avger: Kent Kumpula (SD)."
    )
    [vote] = votes.parse_markdown(text)
    assert (vote.tally_yes, len(vote.records), vote.records_match_tally) == (21, 21, False)


def test_votes_quoted_in_other_documents_are_not_stored(data):
    document, _ = data.add_document("protokoll", "Protokoll", f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}")
    pipeline.extract_votes(data.db, run=data.run)
    assert data.count("core_vote") == 1
    data.set("core_document", document, doc_type="arende")
    pipeline.extract_votes(data.db, run=data.run, force=True)
    assert data.count("core_vote") == data.count("core_voterecord") == 0


def test_multiple_blocks_and_standalone_between():
    first = "Omröstningsdetaljer\nJa-röst avger:\nErik Pelling (S).\n"
    middle = "Med 1 ja-röster mot 0 nej-röster beslutades bifall.\n"
    second = "Omröstningsdetaljer\nNej-röst avger:\nKent Kumpula (SD).\n"
    parsed = votes.parse_markdown(first + middle + second)
    # The middle tally matches neither block's lists, so it stands alone
    # between the two block votes.
    assert len(parsed) == 3
    assert parsed[0].records[0].party_code == "S"
    assert parsed[1].has_details is False and parsed[1].tally_yes == 1
    assert parsed[2].records[0].party_code == "SD"


def test_rounds_inside_one_block():
    # One "Omröstningsdetaljer" section can carry several numbered rounds, each
    # with its own lists; round 2's lists must not merge into round 1's vote.
    text = (
        "Omröstningsdetaljer Omröstning nr 1\n"
        "Ja-röst avger:\nErik Pelling (S).\nNej-röst avger:\nTherez Almerfors (M).\n"
        "Omröstning nr 2 Nej-röst avger:\nKent Kumpula (SD).\nAvstår:\nStefan Hanna (UP).\n"
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 2
    assert [(r.stance, r.party_code) for r in parsed[0].records] == [("ja", "S"), ("nej", "M")]
    assert [(r.stance, r.party_code) for r in parsed[1].records] == [("nej", "SD"), ("avstar", "UP")]


def test_tail_tally_becomes_standalone_vote():
    parsed = votes.parse_markdown(
        f"Omröstningsdetaljer\nJa-röst avger:\nErik Pelling (S).\nMed 1 ja-röster mot 0 nej-röster beslutades bifall."
    )
    assert len(parsed) == 2  # the block vote + the tail tally as a standalone vote
    assert parsed[1].has_details is False
    assert parsed[1].tally_yes == 1


def test_markdown_syntax_is_flattened():
    # xberg markdown: heading markers, bold emphasis and page furniture must
    # not interfere with list parsing.
    text = (
        "## § 45\n**Val av justerare samt justeringsdag**\n### Beslut\n*Jennie Claesson (L)* anmäler.\n"
        "### Omröstningsdetaljer\nJa-röst avger:\nErik Pelling (S) och Tobias Smedberg (V).\n"
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    assert [r.member_name for r in parsed[0].records] == ["Erik Pelling", "Tobias Smedberg"]


def test_vote_type_classification():
    assert votes._classify_vote("", "Med 2 ja-röster mot 1 nej-röster beslutades avslag.") == "avslag"
    # The outcome sentence decides, even when the proposition mentions several types.
    assert (
        votes._classify_vote(
            "Rösta JA för bifall, rösta NEJ för att återremittera ärendet.",
            "Med 3 ja-röster mot 2 nej-röster finner ordföranden att beslutat att återremittera ärendet.",
        )
        == "ateremittera"
    )
    assert votes._classify_vote("", "Kommunfullmäktige valde Anna för ett år framåt.") == "val"
    assert votes._classify_vote("", "Något helt annat.") == "annat"


def test_decision_text_extraction():
    assert (
        votes._decision_text(
            "Med 44 ja-röster mot 36 nej-röster finner ordföranden att kommunfullmäktige "
            "beslutar att bifalla kommunstyrelsens förslag."
        )
        == "bifalla kommunstyrelsens förslag"
    )
    assert votes._decision_text("Med 39 ja-röster mot 40 nej-röster beslutades avslag.") == "avslag"
    assert votes._decision_text("Ingen beslutsmening här.") == ""


def test_reservations_and_yttranden_parsed():
    text = (
        "Omröstning begärs och genomförs.\n"
        "Rösta Ja för bifall till kommunstyrelsens förslag, rösta Nej för bifall till motionen.\n"
        "Med 6 ja-röster mot 2 nej-röster beslutades bifall.\n"
        "Reservationer Närvarande ledamöter (M), (KD) och (SD) reserverar sig mot beslutet.\n"
        "Närvarande ledamöter (C) reserverar sig mot beslutet med följande motivering: "
        "Centerpartiet anser att frågan borde ha utretts mer.\n"
        "Särskilda yttranden Lina Hamberg (UP) inkommer med särskilt yttrande: "
        "Utvecklingspartiet anser att projektet ska skrotas.\n"
        f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}"
    )
    parsed = votes.parse_markdown(text)
    assert len(parsed) == 1
    reservations = parsed[0].reservations
    assert [(r.kind, r.party_codes) for r in reservations] == [
        ("reservation", ["M", "KD", "SD"]),
        ("reservation", ["C"]),
        ("yttrande", ["UP"]),
    ]
    assert reservations[2].member_name == "Lina Hamberg"
    # Heading words must not leak into entry text or names.
    assert not reservations[0].text.startswith("Reservationer")
    assert reservations[0].text.endswith("reserverar sig mot beslutet.")
    assert reservations[1].text.startswith("Närvarande ledamöter (C)")
    assert reservations[2].text.startswith("Lina Hamberg (UP) inkommer")


def test_printed_agenda_item_captured_from_heading(data):
    text = (
        "§ 18 Svar på motion om att utreda en breddning av Kungsängsbron från Therez Almerfors (M) "
        "KSN-2024-03238 Beslut Kommunfullmäktige beslutar att bifalla kommunstyrelsens förslag.\n"
        "Omröstning begärs och genomförs.\n"
        "Med 6 ja-röster mot 2 nej-röster finner ordföranden att kommunfullmäktige beslutar att "
        "bifalla kommunstyrelsens förslag.\n"
        f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}"
    )
    data.add_document("protokoll", "Protokoll", text, page=39)
    pipeline.extract_votes(data.db, run=data.run)
    number, title, *rest = data.one(
        "SELECT printed_agenda_number, agenda_title, vote_type, decision_text, page, tally_yes, tally_no, records_match_tally FROM core_vote"
    )
    assert number == 18 and "Kungsängsbron" in title
    assert rest == ["bifall", "bifalla kommunstyrelsens förslag", 39, 6, 2, 1]  # found on the page


def test_extract_votes_pipeline_and_idempotency(data):
    reservation = "Reservation\nLedamöter för (M) reserverar sig mot beslutet."
    data.add_document("protokoll", "Protokoll", f"Omröstningsdetaljer\n{JA_LIST}\n{NEJ_LIST}\n{reservation}")
    first = {"versions": 1, "votes": 1, "records": 8, "failures": 0}
    assert pipeline.extract_votes(data.db, run=data.run) == first
    assert data.one("SELECT vote_parser_version FROM core_documentversion") == votes.VOTE_PARSER_VERSION
    assert data.rows("SELECT member_name, party_code, stance FROM core_voterecord ORDER BY position")[0] == ("Erik Pelling", "S", "ja")

    # Stamped versions are skipped; --force replaces rows instead of duplicating them.
    assert pipeline.extract_votes(data.db, run=data.run)["versions"] == 0
    assert pipeline.extract_votes(data.db, run=data.run, force=True) == first
    assert (data.count("core_vote"), data.count("core_voterecord")) == (1, 8)
