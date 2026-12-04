# BlastBridge live demo — presenter run sheet

Five minutes, one laptop, fictional data only. Every step below has a recovery move.

## One-minute demo: finding → evidence → approved correction (December 4)

Works offline with no API key. Before you start: **Home → Demo / Advanced → Reset to demo state**
(tick the confirmation), then open **Unit**. Browser zoom 110 %.

| # | Time | Click | Say |
|---|---|---|---|
| 1 | 0:00 | **Unit** → Documentation quality → **Review 3 records** | "Leadership sees the gaps first. Three approved range days are missing a launcher's activity count. Unknown is not zero." |
| 2 | 0:08 | **Resolve** on 23 Jun 2026 (EVT-DEMO-03) | "The original record, the missing count, and a progress strip showing where this case stands." |
| 3 | 0:15 | **Import external records → Use fictional sample file** | "The range control system has its own records. Four received, three ready, one needs attention because a name doesn't match the roster. Nothing is approved here." |
| 4 | 0:25 | **Create 3 review drafts → Continue resolving EVT-DEMO-03** | "Original says Unknown, the supplemental record says 10. The proposal shows Unknown → 10 and which source supports it." |
| 5 | 0:35 | **Create correction draft → Approve correction** | "A person approves. The original isn't overwritten: it's kept as superseded evidence, and the record history shows exactly what changed." |
| 6 | 0:45 | Affected personnel → Reese Calder → **Occupational history** | "Reese's history now has six known counts and one Unknown. The unit's Unknown-count finding drops from three to two. No double counting." |
| 7 | 0:53 | **Export → Download PDF report** | "And it's shareable: a readable report and versioned JSON from the same data. From fragmented records to a reviewed history another authorized system could use." |

Conflict example for Q&A: after the import, **Unit → Possible shared event → Resolve** (EVT-DEMO-06):
the range record says 9 launches, the original says 10; BlastBridge blocks the correction until a person
chooses a source or keeps Unknown.

## Previous one-minute demo: Unit Intelligence → Occupational History

Works offline with no API key. Before you start: **Home → Demo / Advanced → Reset to demo state**
(tick the confirmation), then open **Unit**. Browser zoom 110 %.

| # | Time | Click | Say |
|---|---|---|---|
| 1 | 0:00 | **Unit** | "This is the unit view. Every number comes from approved records: 12 people, 11 approved events on 11 distinct days over the last 12 months. Months with no records say *No records*. That doesn't mean no training happened." |
| 2 | 0:12 | **Documentation quality → Possible shared event → View details → Compare records** | "BlastBridge finds the gaps in the records. These two drafts look like the same range day. Here is the evidence map and the field-by-field comparison. Unknown stays Unknown, and a person decides." |
| 3 | 0:25 | **Personnel overview → Reese Calder → History** | "Occupational pattern and medical follow-up are separate columns. Nobody is ranked. Here is one person's longitudinal history." |
| 4 | 0:35 | Point at the tiles, timeline and month strip, then **Documentation limitations** | "Approved events, weapon systems, and five known plus two Unknown activity counts. Hollow rings are Unknown counts, and hatched months have no available records. The recorded span is not service coverage." |
| 5 | 0:47 | **Export → Download PDF report**, then **Download JSON** | "A readable report and a versioned JSON export, both built from the same report object. That makes it easy to share with a records system or a clinician, without turning counts into dose or risk." |
| 6 | 0:58 | (Close) | "BlastBridge has grown from AI-assisted intake into occupational record review and information sharing." |

Reset again after rehearsing if you approved or edited anything. The dashboard, history and exports
only read records; opening them never changes stored data.

## 30 minutes before

1. Start the app in **presentation mode** from the repository root (Python 3.12 venv active):

   ```powershell
   $env:BLASTBRIDGE_DEMO_MODE = "replay"      # suggested Ask requests use recorded, instant responses
   $env:ANTHROPIC_API_KEY = "<key>"           # optional: enables the live photo/text moment
   streamlit run app/streamlit_app.py
   ```

   Presentation mode keeps the scripted Ask requests and the bundled demo board deterministic and instant,
   even with a key set (both are labelled as recorded demo responses in the app). Free-typed questions and
   any other uploaded photo use live AI when a key is present.
2. Open `http://localhost:8501`, then **Home → Demo / Advanced → Reset to demo state** (tick the
   confirmation). This restores the fictional fixtures and the 19 Oct 2026 demo date.
3. Browser zoom 110–125 % for the projector; close other tabs; turn off notifications.
4. Dry-run steps 1–7 once, then **Reset again — required**: rehearsing step 6 (approve) and step 7
   ("Create training draft") changes the data, and the scripted duplicate request only works on fresh demo data.
5. Keep the backup recording open in another window (see *If everything fails*).

## The story (say this first, 20 seconds)

> Blast overpressure from routine weapons training is a recognised occupational concern, but the
> records of who was exposed, when, and how often are scattered across range logs, whiteboards and
> memory. BlastBridge turns those records into a reviewable occupational history, surfaces people
> whose patterns or reported symptoms deserve attention, and never lets AI make the decision.
> Exposure is not injury, and BlastBridge never diagnoses.

## Click path

| # | Time | Click | Say | If it goes wrong |
|---|---|---|---|---|
| 1 | 0:20 | **Home**. Point at **Needs attention**. | "Two people need a human look today, for different reasons. Amber is deterministic medical follow-up; violet is an occupational-pattern review signal. They are never merged into a score." | — |
| 2 | 0:50 | **Jordan Pike** → amber band → **View Follow-up** | "This guidance comes from fixed TBICoE/CDC rules, not the model. The AI cannot write medical text." | Nav bar always works: **People → Jordan Pike**. |
| 3 | 1:30 | **People → Reese Calder → Summarize Reese for review** | "The analyst used BlastBridge's own tools. Every section of this Review brief is grounded." | If a notice appears, click **Use demo date (19 Oct 2026)** and click the request again. |
| 4 | 2:10 | Click a record citation, then the **Unknown count** citation, then **Occupational pattern assessment** | "Click any citation and you see the structured source, not AI prose. Unknown stays Unknown — never zero. The pattern model compares dates against a fictional HIMARS scenario reference; it's a review signal, not a risk score." | Citations open inline; nothing navigates away. |
| 5 | 3:00 | **Log training event → Upload / photograph record** → `examples/fictional/intake/demo_range_board.jpg` → **Create proposal** | "A phone photo of a handwritten range record. This is Claude Vision's recorded read of it — I'll do a live one in a minute. BlastBridge resolves names against the roster and the weapon against the catalog. Launcher 2 was written as '?' — it stays Unknown." | In presentation mode the bundled board always uses its recorded read (works offline). Or use **Describe / paste → Use demo replay**. |
| 6 | 3:40 | At **Review event** → **Approve event** | "Nothing is recorded until a human approves. One decision: approve, edit, save for later, or discard." | **Save for later** sends it to **Review** (badge count goes up). |
| 7 | 4:10 | **Home → Find possible duplicate records → Compare sources** | "Two separately recorded drafts look like the same range day. The Evidence map shows why: shared people, which record supports which fact, and that the reconstruction still needs human review." | If it says it couldn't produce a grounded answer, the data was changed by a rehearsal: **Home → Demo / Advanced → Reset to demo state**, then repeat. If the map is slow, the comparison table below carries the same facts. |
| 8 | 4:40 | (Close) | "AI proposes; deterministic rules and people decide; everything is traceable." | — |

## Optional live moment: photograph a handwritten board (+60 s)

Only with a working key and network, and **not** in place of step 5 (keep the bundled board as the safe path).

1. Before going on stage, hand-write a small *fictional* board on paper or a whiteboard, e.g.
   `2026-10-19 · Demo Range North · HIMARS · Live-fire qualification`, `Launcher 1 — 6` with
   Chief Avery Kestrel / Gunner Jordan Pike / Driver Riley Marsh, and `Launcher 2 — ?` with Casey Thorne /
   Morgan Vale / Taylor Brook. Use only names from the fictional roster (People page).
2. On stage, photograph it with the phone, transfer it (AirDrop/cable), and upload it at
   **Log training event → Upload / photograph record → Create proposal** (about 10 s).
   Say: "Any real range log works the same way — names only resolve if they are written and on the roster."
3. Phone tips: iPhone saves HEIC by default — set *Settings → Camera → Formats → Most Compatible* (JPEG) the
   day before, or upload a screenshot of the photo. Large photos (up to 20 MB) are rotated and resized
   automatically. If the live read fails, say "here's the recorded one" and upload the bundled board.

## Likely judge questions

- **Does it diagnose TBI or predict injury?** No. It records occupational activity and applies fixed,
  published follow-up rules to human-confirmed reports. No injury probabilities or risk scores.
- **How do you stop the AI from making things up?** Bounded tool calls; names must resolve through the
  roster tool and weapons through the catalog; exact counts need explicit text; a Python grounding
  gate validates every proposal; analyst citations must reference evidence the tools actually
  returned; medical text is application-owned; a human approves every record.
- **How do you know the AI works?** Three live evaluations on fictional data, committed in the repo:
  text intake 12/12, photo intake 8/8 (including a prompt-injection instruction written on the board,
  which did not change any count), and the analyst 5/5 grounded with every citation
  resolving. On two analyst requests the medical-content guard withheld the model's wording and showed
  deterministic text instead — the boundary working as designed.
- **What is the ML?** An IsolationForest fitted at runtime on an SME-informed *fictional* HIMARS
  scenario reference, comparing event-day cadence features. Only "atypical elevated" cadence raises
  a review signal; symptoms and physical-event counts are excluded from the model.
- **What about the photo — could it be tricked?** Image text is treated as data, never instructions;
  the transcription is labelled "check against image", the image stays beside the decision, and a
  human approves. Uploads are size/type checked and never stored.
- **Is any of this real data?** No. All people, units and events are invented. Uploading real
  personnel, medical or operational records is explicitly out of scope.
- **What would production need?** Authentication and roles, an accredited data store, validated
  references from real (approved) data, clinical governance of the follow-up rules, and audit logging.

## If everything fails

- Network down: presentation mode needs no network for steps 1–4, 6–7, and the bundled photo replays offline.
- App crashed: `Ctrl+C`, run the start command again, Reset to demo state, resume at the current step.
- Laptop failure: play the backup recording `docs/demo/blastbridge-demo.webm` and narrate over it.
