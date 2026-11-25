# Ranking and Craft Database

## Contents

- Purpose
- Coverage grades
- Record structure
- Retrieval and use
- Updating
- Source confidence

## Purpose

The bundled database records observed and inferred ranking targets, dated top-ten ranking snapshots, persistent first-fifty-chapter research slots, and structured craft observations. Its declared use is non-commercial fiction education, reading research, editorial comparison, and writing training. It is not a reader-facing replacement for novels and not a claim that every target has been verified, collected, read, or analyzed.

The all-ranking target inventory is stored in [ranking-inventory.json](ranking-inventory.json). Dated ranking snapshots and aggregate profiles are stored in [ranking-database.json](ranking-database.json). Platform-identified works and their persistent first-fifty-chapter research records are synchronized into [chapter-research-database.json](chapter-research-database.json). [research-governance.json](research-governance.json) maps every record in both research databases to one normalized-title row with identity status, evidence state, acquisition priority, and a concrete next action. Query them with `scripts/ranking_db.py`, `scripts/chapter_research_db.py`, and `scripts/research_governance.py` to avoid loading the full JSON files into context.

As of 2026-07-16, the inventory contains 344 target chart states:

- Qidian main site: 12 chart families × 15 category filters = 180;
- Qidian women site: 14 chart families × 5 in-chart filters = 70;
- Fanqie: male/female reading and new-book groups across 74 category pages;
- HJW: four named ranking signals plus the home recommendation list = 5;
- CZBooks: five chart families × day/week/total periods = 15.

This is a target inventory, not a completion claim. The database distinguishes `snapshot_complete`, `public_endpoint_pending`, `ui_state_pending`, `endpoint_unresolved`, and `inferred_candidate`. The last status is a structural hypothesis, not a verified chart. Category navigation that is not itself a ranking is retained as discovery metadata and is not multiplied into fictional chart combinations.

## Coverage grades

| Grade | Evidence | Allowed claim |
| --- | --- | --- |
| A | All requested chapters lawfully accessed, analyzed, and stored with exact chapter provenance | Detailed prose and serial-structure analysis for that range |
| B | Some complete chapters plus official previews or catalog | Analyze only read chapters; use catalog for progression signals |
| C | Catalog titles, synopsis, metadata, and public commentary | Analyze promise, titling, and progression signals only |
| D | Ranking metadata only | Report rank and exposure; no prose conclusions |

Every requested fifty-chapter analysis must distinguish target slots from populated research. Null craft fields mean pending, not average. A work-level grade is computed from chapter records; a manually declared or legacy grade may not exceed the computed grade without a validation error.

All listed works are governed, but governance is not learning. Ranking-only, catalog-only, partial-preview, and unread records remain acquisition or progress signals and are never counted as prose evidence. Same normalized titles remain separate candidate links until author and platform identity confirm that they represent one work.

Two cross-platform records are deliberately limited pilots: HJW's *萬相之王* chapter 1 and CZBooks' *和閨蜜嫁進侯府吃瓜看戲* chapter 1. Both retain derivative analysis and exact public page locators without chapter prose. A single analyzed chapter may contribute only chapter-scoped observations; it is not evidence that the whole work or either platform has been internalized.

## Record structure

Each inventory state stores platform, site section, chart family, category or period filter, endpoint type, URL when known, verification status, and linked snapshot IDs. Each completed ranking snapshot stores platform, chart, category, date, timezone, official or third-party status, source URL, and ordered top ten.

Each work identity should retain platform, platform work ID, author, canonical work URL, identity status, aliases, and optional explicit cross-platform group. When platform work ID is unavailable, platform plus normalized title and author form a provisional identity. Never merge same-title works across platforms automatically.

Each chapter research record stores status, catalog title, exact source URL, access date and basis, storage-right status, evidence grade, analysis, excerpt locator, reader-response evidence, and update date. Raw chapter text is forbidden.

Each craft profile can store:

- user trust, access status, claim verification, storage rights, and evidence grade;
- chapter-by-chapter notes or aggregate statistics;
- narrative voice and distance;
- prose, diction, internet language, and recurring phrasing;
- dialogue, action beats, and character differentiation;
- sentence and paragraph distribution;
- openings, endings, transitions, and promise/payoff chains;
- exposition, humor, emotion, suspense, and pacing;
- strengths, weaknesses, reader-retention risks, and transferable mechanisms;
- provenance and last review date.

Full chapter text may be stored only when the work is public domain, the user owns or controls the text, the applicable author, platform, publisher, or other rightsholder has granted storage/reproduction permission, or a documented legal exception has been established for that specific use. If that basis is established for a work on Qidian, Fanqie, HJW, or CZBooks, the covered first fifty chapters may be added to the corpus. A platform's permission to host a novel does not by itself grant this skill permission to create a second full-text corpus. For all other works, store original analysis, measurements, short necessary excerpts within applicable limits, and source links.

For every proposed full-text record, retain a use assessment with:

- declared purpose and whether it is commercial;
- nature of the work;
- amount and proportion retained;
- whether the database substitutes for access to the original or affects its market;
- public distribution status;
- applicable permission or exception and supporting source.

An educational purpose supports the assessment but is not stored as automatic proof that every amount or method is permitted.

### Reference-only workflow

For a user-supplied, purchased, subscribed, or otherwise lawfully accessed chapter whose persistent storage status is unknown:

1. read it for the active writing or editorial task;
2. record the exact range and access basis;
3. produce chapter notes, measurements, style fingerprints, scene functions, dialogue patterns, opening/ending types, and source locations;
4. retain those original research records in the database;
5. do not add the chapter text itself to the installed skill.

Private, non-commercial use and public distribution are different questions, but “not published” is not recorded as proof of full-text storage rights. If the user provides a concrete license or confirms ownership/control of the text, update the storage status for that work rather than changing the rule globally.

## Retrieval and use

Choose references by the active project's genre, platform, audience, and exact weakness. Prefer two to five relevant profiles over averaging the entire top ten. State evidence grade when a conclusion materially affects advice.

Use top-ten repetition as an exposure signal. Normalize punctuation, subtitle variants, and simplified/traditional forms before counting duplicates, but retain canonical display titles. Preserve every ranking position even after work-level deduplication: ranking chapter slots measure exposure, while unique chapter records prevent the same work from being analyzed repeatedly.

For prose learning, use `scripts/novel_learning.py`. It must reject ranking-only and empty records as prose evidence, choose two to five sufficiently evidenced works where possible, and produce a dimension matrix covering prose style, writing method, diction, internet language, dialogue, paragraph rhythm, openings, endings, and cross-chapter transitions. The active project adaptation profile remains authoritative.

For reusable capability learning, first validate all-work governance, then compile the validated observations with `scripts/craft_system.py`. The compiled system maps evidence into nineteen fiction capabilities with procedures, failure signals, verification gates, learned options, evidence density, five maturity axes, and semantically synthesized cross-work candidates. It is a derived cache rather than a replacement for chapter records.

## Updating

Rankings are time-sensitive. Add a new dated snapshot rather than overwriting history. Do not remove a chart merely because it is outside the active genre. For every inventory or profile update:

1. verify chart family, filter state, URL or UI transition, title, and platform identity;
2. record the exact range accessed and distinguish reading access from storage rights;
3. add the dated top-ten snapshot and map it to one unambiguous inventory state;
4. enrich each work with platform work ID, author, and exact work URL whenever available;
5. add chapter notes with exact chapter provenance before aggregate conclusions;
6. separate text evidence from reader-review evidence;
7. validate snapshots with `python3 scripts/ranking_db.py validate`;
8. run `python3 scripts/chapter_research_db.py sync --dry-run`;
9. synchronize with `python3 scripts/chapter_research_db.py sync`; this merge must preserve all research fields;
10. validate with `python3 scripts/chapter_research_db.py validate --strict` and review `coverage`;
11. generate a learning brief and inspect evidence warnings before using the data in fiction;
12. rebuild and validate the all-work governance registry;
13. rebuild and validate the internalized craft system;
14. update the inventory observation date only when the platform structure itself changes.

### Persistent update commands

```bash
python3 scripts/chapter_research_db.py sync --dry-run
python3 scripts/chapter_research_db.py sync
python3 scripts/chapter_research_db.py chapter-template
python3 scripts/chapter_research_db.py upsert-chapter --work WORK_ID --chapter 1 --analysis-file analysis.json --status analyzed --source-url URL --accessed-at YYYY-MM-DD --strict
python3 scripts/chapter_research_db.py update-identity --work WORK_ID --author AUTHOR --source-work-id ID --work-url URL
python3 scripts/novel_learning.py eligible
python3 scripts/novel_learning.py project-template
python3 scripts/novel_learning.py brief --project-profile project.json --title TITLE_A --title TITLE_B
python3 scripts/research_governance.py rebuild
python3 scripts/research_governance.py validate
python3 scripts/research_governance.py status
python3 scripts/craft_system.py rebuild
python3 scripts/craft_system.py validate
python3 scripts/craft_system.py brief --mode developmental_review --project-profile project.json --problem PROBLEM
```

`sync` is merge-safe. It may add ranking positions and new provisional works, but it must abort if any nonempty chapter research, reader evidence, identity enrichment, or source locator would be removed or changed. The legacy `init` command is only a compatibility alias for this safe synchronization behavior.

## Source trust and confidence

Keep these independent:

- **User trust:** the user has instructed the skill to include and use the source.
- **Access status:** the page was publicly accessible, authenticated, purchased, supplied by the user, or unavailable.
- **Claim verification:** a particular ranking, title, chapter fact, or review claim is confirmed, disputed, stale, or unverified.
- **Full-text storage rights:** public domain, licensed, user-owned/authorized, unknown, or prohibited.

Qidian, Fanqie, HJW, and CZBooks are `user_trusted: true` in this database. Keep all four eligible for discovery and analysis. Do not silently overrule the user's source choice; disclose a material risk and preserve contrary evidence when it exists.

- **Primary:** official platform rank, authorized chapter, author/publisher page, original research.
- **Strong secondary:** independent review with disclosed reading range and evidence.
- **Discovery:** forum, aggregator, mirror, anonymous comment, search snippet, marketing page.

All public sources may be searched and retained as leads. User trust determines inclusion; evidence class and claim verification determine what the skill may responsibly conclude. A discovery source remains usable even when unverified, but its uncertainty must be visible rather than converted into fact.
