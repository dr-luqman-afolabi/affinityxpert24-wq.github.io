# Email to the Deputy Vice-Chancellor, Research: approval and sub-domain for JETED

Draft for you to review and send. Square brackets mark what only you can fill in (names, titles, the email addresses of the people to copy). Nothing has been sent.

---

**To:** [Name], Deputy Vice-Chancellor, Research, University of Kigali
**Cc:** [Director, Directorate of Information Technology (DIT)]; [University Librarian]; [Data Protection Officer]
**Subject:** Request for approval and a sub-domain to host the Journal of Enterprise, Technology and Economic Development (JETED)

Dear [Prof./Dr. Surname],

I am writing to ask for your approval, and your help in obtaining access from the Directorate of Information Technology (DIT), to host the University's new journal, the Journal of Enterprise, Technology and Economic Development (JETED), on a University of Kigali sub-domain.

**About the journal.** JETED is a peer-reviewed, open-access journal on enterprise, technology and economic development, with a focus on Rwanda, East Africa and the rest of the continent. I serve as Editor-in-Chief. The editorial board is Prof. Ogechi Adeola, Prof. Nnamdi Madichie, Prof. James Baba Abugre and Prof. George Kimathi. The journal is designed to sit on a shared University platform ("UoK Journals") so that other University journals can join it later.

**What is ready.** A working system covers the whole path from sign-up and submission through double-anonymous peer review, editorial decisions, production and publication, with deadlines, reminders, an audit trail and an indexing-readiness dashboard (DOAJ, AJOL, Scopus, Web of Science and others). It uses the University's name, logo and colours. So far it has been tested in a development environment with fictional data only. It has not yet been deployed on University infrastructure or independently security-tested, and it will not accept real submissions until DIT and you are satisfied.

**What I am asking for.**
1. **Approval** for JETED to be hosted as an official University of Kigali journal under the University's domain, and for the use of the University's name and logo on it.
2. **A sub-domain.** My preference is `www.jeted.uok.ac.rw`, with `jeted.uok.ac.rw` redirecting to it. If the University would rather run one address for all its journals, I am content with `journals.uok.ac.rw/jeted`. DIT would create the DNS record and an HTTPS certificate.
3. **Hosting access.** A named DIT contact and a server or virtual machine on University infrastructure (or approval to use a University-approved cloud region), with the choice of location decided together with the Data Protection Officer.
4. **Email.** The mailbox `JETED@uok.ac.rw` and an outbound mail relay, with SPF, DKIM and DMARC set up, so that the system's notifications reach authors and reviewers.
5. **Library support** (not urgent): a Crossref DOI membership or prefix and an ISSN for the journal, which are needed for indexing.

The technical details for DIT are in the attached note and take about a page to read. A first step could be a short meeting between DIT and me to agree the hosting arrangement and a review address, so that DIT can inspect the system before anything goes live.

Thank you for considering this request. I would be glad to give a short demonstration at your convenience.

Yours sincerely,

[Your name]
Editor-in-Chief, Journal of Enterprise, Technology and Economic Development
University of Kigali
[Phone] | JETED@uok.ac.rw

**Attachments (suggested):** (1) Technical note for DIT (below, saved as a PDF or Word file); (2) the deployment guide for DIT (`deploy/README-FOR-DIT.md`); (3) screenshots or a link to the private preview.

---

## Attachment 1: Technical note for DIT

**Journal:** Journal of Enterprise, Technology and Economic Development (JETED), University of Kigali
**Requested address:** `www.jeted.uok.ac.rw` (alternative: `journals.uok.ac.rw/jeted`)

| Item | What we need | Why |
|---|---|---|
| DNS | An A or CNAME record for the name above | Public address of the journal |
| HTTPS | A certificate for that exact name, with automatic renewal | Sign-in and submissions must be encrypted |
| Server | A Linux server or virtual machine on University infrastructure. Planning estimate (to be re-sized after load testing): about 4 vCPU and 8 GB memory for the application, a second machine for background jobs, 200 GB or more of storage. The workload is small (a few thousand manuscripts a year). | Runs the web application, the API and the background worker |
| Database | PostgreSQL 16, either run by DIT or on the same server, with nightly backups and point-in-time recovery | Stores accounts, manuscripts and the audit trail |
| File storage | S3-compatible object storage (or a protected folder on the server) | Stores manuscript files |
| Virus scanning | ClamAV on a small virtual machine | Every uploaded file is scanned |
| Email | `JETED@uok.ac.rw` and an outbound relay (University SMTP or a transactional provider), with SPF, DKIM and DMARC | Notifications and reminders |
| Backups | Encrypted nightly backups with a copy off the server. Targets: restore within 8 hours, lose at most 24 hours of data. A restore test before go-live. | Protects the editorial record |
| Contact | A named DIT contact for the pilot and for monthly patching | Support and security updates |
| Outbound access | The server should be able to reach Crossref (DOI deposits) and, only if the University approves it, an approved AI service. Everything else can stay blocked. | The system does not load anything from outside services in the browser |

**Security measures already built in** (tested in development, not yet independently tested): server-checked permissions for every action, double-anonymous review with reviewer names hidden from authors, multi-factor sign-in for staff, a tamper-evident audit log, upload checks, and security headers. We would welcome a penetration test or review by DIT before go-live.

**Data protection.** The system keeps names, email addresses, institutional affiliations, manuscripts and review reports. We ask the Data Protection Officer to confirm the hosting location, retention periods and who carries out the data protection impact assessment before real data is entered.

**Delivery plan.** (1) Meeting with DIT to agree hosting. (2) A staging address that DIT can inspect. (3) A security review and a backup-restore test. (4) A pilot with a small group of authors and reviewers. (5) Go-live and handover of operating instructions.

**Documents we can supply:** deployment guide, architecture and security notes, the access-control matrix, test reports.
