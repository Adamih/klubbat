-- Everything that is collected and parsed. Applied by ingest/db.py, which keeps
-- the number of the last applied file in PRAGMA user_version. To change the
-- schema, add 002_….sql; never edit a file that has been applied.
--
-- Times are UTC, as "2026-10-14 21:15:34.194115". Ids are never used again
-- (AUTOINCREMENT): they are part of the site's addresses.

-- A municipality or region. The slug identifies it.
CREATE TABLE core_authority (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now'))
);

-- A decision-making body, such as kommunfullmäktige.
CREATE TABLE core_body (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    authority_id INTEGER NOT NULL REFERENCES core_authority ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    seat_count INTEGER, -- elected members, to check vote figures against
    UNIQUE (authority_id, slug)
);

CREATE TABLE core_meeting (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    body_id INTEGER NOT NULL REFERENCES core_body ON DELETE CASCADE,
    date TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    UNIQUE (body_id, source_url)
);

CREATE TABLE core_agendaitem (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id INTEGER NOT NULL REFERENCES core_meeting ON DELETE CASCADE,
    agenda_number INTEGER,
    agenda_number_end INTEGER, -- for a range as published: "7-12."
    minutes_paragraph_number INTEGER,
    diarienummer TEXT,
    title TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT ''
);
CREATE INDEX agendaitem_meeting ON core_agendaitem (meeting_id);
CREATE UNIQUE INDEX uniq_agendaitem_meeting_number ON core_agendaitem (meeting_id, agenda_number)
    WHERE agenda_number IS NOT NULL;

-- A logical document, identified by the address it was first seen at. A source
-- that publishes the same file again at a new address gives it a content_key;
-- those publications are associations of one document.
CREATE TABLE core_document (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'annat',
    primary_source_url TEXT NOT NULL UNIQUE,
    content_key TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    current_version_id INTEGER REFERENCES core_documentversion ON DELETE SET NULL -- the latest retrieved
);
CREATE INDEX document_current_version ON core_document (current_version_id);
CREATE INDEX document_content_key ON core_document (content_key);

-- One revision of a document. The hash identifies the file's content.
CREATE TABLE core_documentversion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES core_document ON DELETE CASCADE,
    sha256 TEXT,
    original_url TEXT NOT NULL,
    stored_path TEXT NOT NULL DEFAULT '', -- below data/originals/
    size_bytes INTEGER,
    retrieved_at TEXT,
    source_revision_label TEXT, -- such as "justerat"
    processing_status TEXT NOT NULL DEFAULT 'pending', -- pending, processed or failed
    processing_error TEXT NOT NULL DEFAULT '',
    ocr_used INTEGER NOT NULL DEFAULT 0,
    extracted_at TEXT,
    markdown TEXT NOT NULL DEFAULT '', -- the document's text
    ir_version TEXT, -- what made the text (ir.py)
    vote_parser_version TEXT, -- what made the version's votes
    decision_parser_version TEXT, -- and its decisions
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now'))
);
CREATE INDEX documentversion_document ON core_documentversion (document_id);
CREATE UNIQUE INDEX uniq_docversion_doc_hash ON core_documentversion (document_id, sha256) WHERE sha256 IS NOT NULL;
CREATE INDEX documentversion_original_url ON core_documentversion (original_url);
CREATE INDEX documentversion_status ON core_documentversion (processing_status);

-- The meeting, and perhaps agenda item, that a document belongs to.
CREATE TABLE core_documentassociation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES core_document ON DELETE CASCADE,
    meeting_id INTEGER NOT NULL REFERENCES core_meeting ON DELETE CASCADE,
    agenda_item_id INTEGER REFERENCES core_agendaitem ON DELETE SET NULL,
    source_context TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now'))
);
CREATE INDEX documentassociation_document ON core_documentassociation (document_id, meeting_id);
CREATE INDEX documentassociation_meeting ON core_documentassociation (meeting_id);
CREATE INDEX documentassociation_agenda_item ON core_documentassociation (agenda_item_id);

-- The text of each page, when pages are known. Gives votes, decisions and
-- search hits their page numbers.
CREATE TABLE core_documentpage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_version_id INTEGER NOT NULL REFERENCES core_documentversion ON DELETE CASCADE,
    number INTEGER NOT NULL,
    text TEXT NOT NULL,
    UNIQUE (document_version_id, number)
);

-- A decision in a protocol ("§ N <title> … Beslut"). Number, title and dnr are
-- kept as printed; the link to the agenda item is worked out by agenda_links.py.
CREATE TABLE core_decision (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_version_id INTEGER NOT NULL REFERENCES core_documentversion ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    printed_agenda_number INTEGER, -- the §, which runs through the year
    printed_agenda_title TEXT NOT NULL DEFAULT '',
    printed_dnr TEXT NOT NULL DEFAULT '',
    agenda_item_id INTEGER REFERENCES core_agendaitem ON DELETE SET NULL,
    decision_text TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'annat',
    page INTEGER, -- where found
    parser_version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    UNIQUE (document_version_id, sequence)
);
CREATE INDEX decision_agenda_item ON core_decision (agenda_item_id);

-- A recorded vote in a protocol. As for decisions, only the latest parse is kept.
CREATE TABLE core_vote (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_version_id INTEGER NOT NULL REFERENCES core_documentversion ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    proposition TEXT NOT NULL DEFAULT '', -- "Rösta Ja för …, rösta Nej för …"
    outcome_text TEXT NOT NULL DEFAULT '', -- "Med 39 ja-röster mot 40 nej-röster …"
    decision_text TEXT NOT NULL DEFAULT '', -- "bifalla kommunstyrelsens förslag"
    vote_type TEXT NOT NULL DEFAULT 'annat',
    printed_agenda_number INTEGER,
    agenda_title TEXT NOT NULL DEFAULT '',
    agenda_item_id INTEGER REFERENCES core_agendaitem ON DELETE SET NULL,
    decision_id INTEGER REFERENCES core_decision ON DELETE SET NULL,
    page INTEGER, -- of the result, where found
    tally_yes INTEGER,
    tally_no INTEGER,
    tally_abstain INTEGER,
    has_details INTEGER NOT NULL DEFAULT 0, -- voters were named
    records_match_tally INTEGER, -- null without a printed result to compare with
    parser_version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    UNIQUE (document_version_id, sequence)
);
CREATE INDEX vote_agenda_item ON core_vote (agenda_item_id);
CREATE INDEX vote_decision ON core_vote (decision_id);

CREATE TABLE core_voterecord (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vote_id INTEGER NOT NULL REFERENCES core_vote ON DELETE CASCADE,
    position INTEGER NOT NULL,
    member_name TEXT NOT NULL,
    party_code TEXT NOT NULL,
    stance TEXT NOT NULL -- ja, nej, avstar or franvarande
);
CREATE INDEX voterecord_vote ON core_voterecord (vote_id);

-- A reservation or special opinion (särskilt yttrande) printed with a vote.
CREATE TABLE core_votereservation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vote_id INTEGER NOT NULL REFERENCES core_vote ON DELETE CASCADE,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL, -- reservation or yttrande
    party_codes TEXT NOT NULL DEFAULT '', -- "M, KD, SD"
    member_name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL
);
CREATE INDEX votereservation_vote ON core_votereservation (vote_id);

-- A motion, interpellation, question or committee case, by its case number (dnr).
-- Municipalities use the same numbers for different cases.
CREATE TABLE core_case (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    authority_id INTEGER NOT NULL REFERENCES core_authority ON DELETE CASCADE,
    dnr TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'arende',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    UNIQUE (authority_id, dnr)
);

CREATE TABLE core_casedocument (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES core_case ON DELETE CASCADE,
    document_id INTEGER NOT NULL REFERENCES core_document ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    UNIQUE (case_id, document_id)
);
CREATE INDEX casedocument_document ON core_casedocument (document_id);

-- The policy areas in classify.py.
CREATE TABLE core_topic (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now'))
);

-- The topic of a decision or of a motion, interpellation or question.
CREATE TABLE core_tag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES core_decision ON DELETE CASCADE,
    document_id INTEGER REFERENCES core_document ON DELETE CASCADE,
    topic_id INTEGER NOT NULL REFERENCES core_topic ON DELETE CASCADE,
    confidence REAL NOT NULL DEFAULT 0, -- 0 to 1
    classifier_version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now'))
);
CREATE UNIQUE INDEX uniq_tag_decision_topic ON core_tag (decision_id, topic_id) WHERE decision_id IS NOT NULL;
CREATE UNIQUE INDEX uniq_tag_document_topic ON core_tag (document_id, topic_id) WHERE document_id IS NOT NULL;
CREATE INDEX tag_topic ON core_tag (topic_id);

CREATE TABLE core_ingestionrun (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f000', 'now')),
    finished_at TEXT,
    scope TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', -- running, success, partial or failed
    error_summary TEXT NOT NULL DEFAULT '',
    meetings_seen INTEGER NOT NULL DEFAULT 0,
    documents_seen INTEGER NOT NULL DEFAULT 0,
    documents_created INTEGER NOT NULL DEFAULT 0,
    versions_created INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0
);
