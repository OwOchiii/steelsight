# SteelSight Documentation

This folder documents the SteelSight PPE detection software in `steelsight/`, and holds the Steelsight ERP documents in `erp_docs/`. Every detection document reflects the code as of 6 November 2026, after the ERP sync and gate work.

## Detection software

| Document | Read it for | Audience |
| --- | --- | --- |
| [SETUP.md](./SETUP.md) | Setting up from scratch: models (training and the TensorRT engine), install, connecting to Supabase, cameras, running the dashboard and the gate screen, troubleshooting | Whoever installs or demos the app; start here to run it |
| [SYSTEM_OVERVIEW.md](./SYSTEM_OVERVIEW.md) | What the system does: gate check-in and check-out with vest linking, violation rules, ERP sync and outbox, configuration, comparison with the target architecture, known issues | Everyone; start here |
| [CODE_WORKFLOWS.md](./CODE_WORKFLOWS.md) | Following the code: each workflow method by method, what every argument and field holds, and the short names used in the code | Anyone new to the code or to Python; start here to read it |
| [TECHNICAL_ARCHITECTURE.md](./TECHNICAL_ARCHITECTURE.md) | Modules, threads, the engine loop, detector backends, tracking and association, rule pseudocode, database tables, events, web layer, configuration, resilience, packaging | Developers |
| [REQUIREMENTS_SPECIFICATION.md](./REQUIREMENTS_SPECIFICATION.md) | Each requirement with its status (met, partial, not met, disabled), and the ERP integration requirements | Product, QA, developers |
| [USE_CASES_AND_ACTORS.md](./USE_CASES_AND_ACTORS.md) | Who uses the app and the 14 things they can do with it, tied to the dashboard tabs | Trainers, product, testers |
| [QUICK_REFERENCE.md](./QUICK_REFERENCE.md) | Connecting to the ERP, commands, file locations, every configuration key, the HTTP API, SQL snippets, troubleshooting | Operators, developers |

## ERP

| Document | Contents |
| --- | --- |
| [erp_docs/tech-stack.md](./erp_docs/tech-stack.md) | ERP technology matrix and the protocols between components |
| [erp_docs/database-design.md](./erp_docs/database-design.md) | The shared PostgreSQL schema, including the `violation`, `check_in`, `ppe_linking` and `face_embedding` tables that detection is meant to write |
| [erp_docs/deployment.md](./erp_docs/deployment.md) | Deploying the ERP on Render and Supabase |

The target architecture for both is in `../steelsight_architecture_v2.drawio`.

## Where to look

| Question | Section |
| --- | --- |
| Why was this person reported, or not? | `SYSTEM_OVERVIEW.md` §5, `TECHNICAL_ARCHITECTURE.md` §6 |
| How does the app know who someone is? | `SYSTEM_OVERVIEW.md` §7 |
| How do I connect it to the ERP? | `QUICK_REFERENCE.md`, *Connect to the ERP* |
| How does check-in and check-out work at the gate? | `SYSTEM_OVERVIEW.md` §6, `TECHNICAL_ARCHITECTURE.md` §7.4 |
| What exactly is written to the ERP? | `TECHNICAL_ARCHITECTURE.md` §8.3 |
| Which setting controls X? | `QUICK_REFERENCE.md`, Configuration keys |
| What's broken right now? | `SYSTEM_OVERVIEW.md` §11 |
| Which local tables and files are written? | `TECHNICAL_ARCHITECTURE.md` §8 |

## Other documents in the repository

These are in Vietnamese at the repository root, and weren't part of this rewrite: `README.md`, `HUONG_DAN_CAI_DAT.md` (installation, replaced by `SETUP.md`), `HUONG_DAN_SU_DUNG.md` (user guide) and `DEMO_README.md`. `DEMO_README.md` explains that this repository is a demo copy of the customer build, with sign-in deliberately switched off. The other three describe the sign-in flow, where the first run creates an admin account.

## Keeping these documents current

Update the documents in the same change as the code. In particular:

- A new config key goes in the `QUICK_REFERENCE.md` tables.
- A new endpoint goes in the `QUICK_REFERENCE.md` API tables.
- A rule change goes in `SYSTEM_OVERVIEW.md` §5 and `TECHNICAL_ARCHITECTURE.md` §6; a gate change in §6 and §7.4.
- A schema change goes in `TECHNICAL_ARCHITECTURE.md` §8.
- A change to what's written to the ERP goes in `TECHNICAL_ARCHITECTURE.md` §8.3, `REQUIREMENTS_SPECIFICATION.md` §4, and a case in `tests/erp_integration_check.py`.
