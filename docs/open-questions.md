# Open questions from all phases

State: 2026-12-29. Each has the answer that I would give and what holds until you answer. Nothing here was decided for you without saying so.
Answer with the number, for example "3: yes, 7: Slack".

## A. Needed before TradeIntel can run on a server
| # | Question | My suggestion | Until then |
|---|---|---|---|
| 1 | Who runs the project once on a computer with Docker and puts it on GitHub? Open since Phase 0 | You or a developer, this week. It is the first run with the official images and of all workflows | Images were tried here with stand-ins only |
| 2 | Which servers? The specification names Angani | One for staging (2 CPU, 8 GB), one for production (4 CPU, 16 GB, 200 GB SSD). Ask Angani for prices and whether they are in Kenya | Nothing is ordered |
| 3 | Which address on the internet, for example app.tradeintel.co.ke? Who manages the DNS? | Two names, staging and production | Placeholder |
| 4 | Which mail service for invitations and passwords? | One with SMTP and TLS. SPF, DKIM and DMARC for your domain | Mail goes to a folder |
| 5 | Who may sign in to the servers, and from where? Who approves a production release in GitHub? | Two people with their own keys, only from office or VPN addresses. You approve | Nobody |
| 6 | Where do alerts go, and who is on duty? | Email and Slack or Telegram to two people | **Alerts reach nobody** |
| 7 | Which service looks at the address from outside? | Any uptime service, every minute | A dead server is not reported |
| 8 | Where is the second place for backups? | Storage at another provider, encrypted as now | **Same machine only** |
| 9 | How long are backups kept? The specification proposes 30 daily and 12 monthly ones; five weeks are built | Five weeks. A year of backups also keeps erased people for a year. Ask the lawyer (18) | Five weeks |
| 10 | Is one server enough at first? | Yes, for a pilot. 99.9 % needs a second server and a copy of the database | One server, about 20 seconds without service per release |
| 11 | Do you approve production, once the [checklist](go-live.md) is done? | Ask me then | **Nothing goes to production** |

## B. Accountant and customs, before the first real invoice
| # | Question | My suggestion | Until then |
|---|---|---|---|
| 12 | Does an accountant agree with [accounting](accounting.md), [sales](sales.md), [stock costing](stock-costing.md) and [landed cost](landed-cost.md)? Above all: accounts, rounding, the date that decides the tax rate, returns after a change of rate, goods paid before they arrive | One meeting with the four papers and [acceptance tests F1 to F4](acceptance-tests.md#finance-with-the-accountant) | Reports are for orientation only |
| 13 | Is one stock value for the whole organisation right, or one per warehouse? Is writing down to a lower value needed? | Whole organisation; ask the accountant about writing down | Whole organisation, no writing down |
| 14 | How do invoices reach KRA eTIMS: own certification, a certified integrator, or by hand? | An integrator. By hand during the pilot | By hand; every paper says that it is not a tax invoice |
| 15 | Which payment connection: M-Pesa through Safaricom, a bank, or none? | None for the pilot, statements as files. Then M-Pesa | Sandbox and CSV |
| 16 | Who enters and checks HS codes and duty rates? | Your clearing agent | No rate is supplied; missing ones are shown |
| 17 | Can you send me one real shipment and one bank and M-Pesa statement, with names removed? | Yes, it is the best test there is | Invented files |

## C. Lawyer, before the pilot with real people
| # | Question | My suggestion | Until then |
|---|---|---|---|
| 18 | How long is each kind of record kept: contacts, locations, photos, notes, activity log, signed delivery notes, bank statements? The [inventory](privacy/processing-inventory.md) has a row for each | Confirm the ones that run now; decide the ones marked "to be decided" | Contacts 24 months, photos and signed delivery notes 12, exact locations 90 days; the rest without an end |
| 19 | Text of the privacy notice in English and Kiswahili | The lawyer writes it from my draft | Real organisations start without one |
| 20 | Registration with the ODPC, impact assessment, and who is controller and processor | Probably both needed, because of locations and watching marketers' work | Open |
| 21 | Are the days for requests right (7, 14, 30)? | As built, confirmed by the lawyer | As built |
| 22 | 30 days to close an organisation and 90 to erase, although tax law asks for years of records | Keep, and make taking the copy a duty in the contract | As built; the owner is told to take a copy |
| 23 | May signed delivery notes stay when a customer asks for erasure? | Yes, as evidence | They stay |
| 24 | Contacts of suppliers abroad, and services outside of Kenya (mail, GitHub, backups) | Part of the same review | Open |
| 25 | Who is told, by whom, within what time, after a breach? | Names into the [incident plan](runbooks/incident-response.md) | Draft without names |

## D. How TradeIntel should behave
| # | Question | My suggestion | Until then |
|---|---|---|---|
| 26 | Should a second person be needed to reverse a payment, or to change the bank details on invoices? | Yes for bank details, no for reversals | One person, recorded |
| 27 | An organisation with one person cannot approve its own orders and landed costs. Keep? | Keep. Such a firm invites its accountant as the second person | Kept |
| 28 | People who count can look up the quantity on the stock page. Take that away from attendants? | Yes, if you count to find losses | They can look |
| 29 | Compare new passwords with known leaks? It asks an outside service, with a part of a fingerprint only | Yes | Not compared |
| 30 | Do the thresholds for good opportunities fit: 50 % margin, 30 % return per month, 5 and 15 businesses? | Look at them after the pilot | As built |
| 31 | Wanted or not: reports as PDF, logo on papers, Chinese characters in PDFs, reminders to customers, commission, scanning with the camera, labels | Logo and scanning first, the rest when somebody asks | Not built |

## E. Business
| # | Question | My suggestion | Until then |
|---|---|---|---|
| 32 | What do the plans cost, what is in each, and how do customers pay you? | Start with one plan and bills by hand | No prices |
| 33 | Do you want the assistant? Then: contract with Google for Gemini, review of the transfer abroad, model, monthly budget, key | Not for the pilot | Sandbox; nothing leaves the server |
| 34 | Is the name TradeIntel free in Kenya and in the app stores? | Search the register before printing anything | Not checked |
| 35 | App for Android and iPhone: accounts in the stores, app ID, and who keeps the signing keys? | Start with the website, which also works offline. Android next | Projects exist, never compiled |
| 36 | Which firm does the penetration test, and what may it cost? | An independent one, on staging, before production | Only my own review |
| 37 | Who does the [acceptance tests](acceptance-tests.md), and which marketers take part in the pilot? | One person per role; three marketers for two weeks | Not done |

## Answered
Photos in PostgreSQL, offline in browser and app, and "decide the best terms" for contacts (Phase 2). Weighted average and FIFO, each organisation chooses (before Phase 5).
