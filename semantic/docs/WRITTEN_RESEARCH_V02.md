# Written Research v0.2

This local study uses the [frozen v0.1 ranker](WRITTEN_MODEL_V0.md). It adds participant descriptions, a follow-up interview, repeat visits and versioned benchmarks. It runs offline. It has no cloud service, automated model training, raw-data reader, outgoing messages or iPhone deployment.

## Try the workflow

Run from the checkout with Python 3.11 or later. This example uses only fictional printmaking data. Use a different folder for live research.

```sh
export PYTHONPATH=semantic/src
work="$(mktemp -d)"
study="$work/study"
python3.12 -m written_ontology.research_v02 init "$study"
python3.12 -m written_ontology.research_v02 example "$study/Synthetic interview.html"
python3.12 -m written_ontology.model_v0 freeze semantic/fixtures/model_v0/reader-feed.json "$work/frozen"
python3.12 -m written_ontology.research_v02 prepare "$study" 1 "$work/frozen"
python3.12 -m unittest discover -s semantic/tests -p 'test_research_v02*.py'
```

Open `index.html` in a browser with JavaScript enabled. The synthetic interview is a standalone preview. It cannot be imported as a participant response. For a complete round trip, use the description and review links in the first case, download the JSON answers, then import them with the command below. Use a separate browser profile for testing if another study uses the same participant IDs.

## One participant at a time

1. Assign a stable pseudonymous slot for all visits. Keep its identity mapping and permission record outside the study. Give the participant only the individual form files. Keep the private index, notebooks, returned files and databases with the researcher. Files are plaintext and use local file permissions.
2. Start with `DATA-<number>/baseline/context.html`. Ask for a free response before showing predictions. The second part covers importance, history, motivation, expertise, participation, conversation, influences, misleading activity, missing coverage and unexpected connections. The optional final list accepts one topic per line. Preserve timing honestly if the participant saw earlier results. Use keyboard dictation for spoken input.
3. Import that download whenever convenient. Independently prepare a frozen prediction file from approved evidence alone. Use `prepare` with a sealed reader directory as shown above. To bring in a previous v0.1 case, use `attach "$study" 1 /path/to/DATA-1` instead. The directory must contain a matching case database. The study copies it locally. The original stays untouched.
4. Let them open their own `model/review.html`. Yes and No judge accuracy. Skip leaves it unknown. The full list supports corrections, additions, hiding and up to ten starred entries. Download feedback. Use the same browser for continuing a review when possible.
5. Import returned files. Each download identifies the participant. Review and interview responses also identify the exact run. Import the description and feedback before handing out the interview.

```sh
python3.12 -m written_ontology.research_v02 receive "$study" /path/to/description.json /path/to/feedback.json
```

6. After at least one answer, skip, addition or correction, open the refreshed index and provide the new `interview.html`. Ask for a free explanation before using the optional dimensions. Participants can skip, revisit, search the full topic inventory, add connections and record uncertainty. Download the completed interview and use the same `receive` command with its returned JSON. The notebook and benchmarks refresh automatically.
7. Open research notes for verbatim responses, original evidence, reasons for the questions, confidence conflicts and participant-reported connections. The study keeps prior versions. Late answers referring to an older interview stay attached to that version. A second download of the same responses does not increase counts. Browser persistence varies for local files. Always keep the original downloads.

## Repeat visits

The index shows follow-up dates one and three calendar months after the first description is received. No reminders are sent. Start each visit with its own new description. Choose one of the following operations for that visit.

```sh
python3.12 -m written_ontology.research_v02 revisit "$study" 1 --wave month1
python3.12 -m written_ontology.research_v02 prepare "$study" 1 /path/to/new-frozen-run --wave month3
```

A revisit presents the previous predictions with a new response history. A new run requires a later snapshot and a changed evidence inventory. Earlier judgments inform follow-up questions only after scoring. The same participant across visits still counts as one person.

## Development and evaluation

Slots 1–5 explore failure modes, 6–10 refine the questions, and 11–20 support development. Slots 21–30 stay unavailable until the evaluation configuration is frozen. Use the actual reader identifier and exact prompt version recorded in the new reader feed as `model` and `versions.prompt`.

```sh
python3.12 -m written_ontology.research_v02 lock "$study" --reader READER_ID --prompt PROMPT_VERSION
```

The lock checks protocol code, model code, templates, shared scoring dependencies, ontology CSVs and ranking weights. It requires per-call citation assignments for new evaluation runs. Keep the sealed checkout available for repeat visits. No software check can establish who actually provided the data, whether an external reader was truly blind or whether an identifier accurately describes its prompt. Record those facts in the research process.

## Data and interpretation

- Each visit has an independent `model/case.sqlite3` with the original predictions, terms, citations and feedback. `responses.sqlite3` stores the separate description, issued question sets, response revisions, explanations, connections, linked topics and benchmarks. `model/private-draft.json` reflects the review. Interview details never silently override it.
- The first 12 follow-ups at most are interleaved across corrections, rejections, possible omissions, low-ranked priorities, prior answers and evidence patterns. Hidden and skipped claims stay out of the automatic queue. All topics can be selected manually.
- Explicit topic lines are matched conservatively. Unmatched lines start a discussion. Missing data, an omission from prose, or a lack of a literal match cannot establish a false prediction. Free prose is retained for human interpretation. The tool makes no claim to infer motivations automatically.
- Review truth, personal importance, interest versus experience, past versus present, activity, conversation value and visibility are independent. Compare interview answers against original review judgments without converting disagreement into a new training label. Connection origins and verdicts are reported by the participant.
- `study-summary.json` includes one current benchmark per prepared visit. Each database retains historical benchmark versions. Analyze participants independently, track judged counts and keep prior-case development results separate from held-out results. Do not count a repeated wave or multiple claims as additional people.

Keep all participant data outside source control. Only the unfilled templates, generic logic and synthetic tests belong in the repository.
