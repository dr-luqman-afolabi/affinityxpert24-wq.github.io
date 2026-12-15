# Authorisation matrix (generated — do not edit)

Source: `openapi.yaml` (`x-roles`, `x-audit`). Regenerate with `python tools/authz_matrix.py`.
A blank cell means **denied** (deny by default). Roles marked † are planned and not yet in `policy.json`.

| Method | Path | admin | author | editor | eic | production† | public | reviewer | system | Audited |
|---|---|---|---|---|---|---|---|---|---|---|
| GET | `/admin/audit` | ✔ |  |  | ✔ |  |  |  |  | read |
| POST | `/admin/break-glass` | ✔ |  |  |  |  |  |  |  | yes |
| PUT | `/admin/settings/deadlines` | ✔ |  |  | ✔ |  |  |  |  | yes |
| GET | `/analytics/summary` | ✔ |  | ✔ | ✔ |  |  |  |  | read |
| POST | `/auth/login` |  |  |  |  |  | ✔ |  |  | yes |
| POST | `/auth/mfa/verify` | ✔ | ✔ | ✔ | ✔ |  |  | ✔ |  | yes |
| GET | `/auth/orcid/callback` |  | ✔ | ✔ | ✔ |  |  | ✔ |  | yes |
| POST | `/auth/register` |  |  |  |  |  | ✔ |  |  | yes |
| POST | `/auth/verify-email` |  |  |  |  |  | ✔ |  |  | yes |
| GET | `/files/{id}/download-url` |  | ✔ | ✔ | ✔ |  |  | ✔ |  | yes |
| GET | `/manuscripts` | ✔ | ✔ | ✔ | ✔ |  |  |  |  | read |
| POST | `/manuscripts` |  | ✔ | ✔ | ✔ |  |  |  |  | yes |
| GET | `/manuscripts/{id}` | ✔ | ✔ | ✔ | ✔ |  |  |  |  | read |
| PATCH | `/manuscripts/{id}` |  | ✔ |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/assign-editor` |  |  |  | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/deadlines/{item}/extension` |  |  | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/decision` |  |  | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/files` |  | ✔ | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/invitations` |  |  | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/production/{step}` |  |  | ✔ | ✔ | ✔ |  |  |  | yes |
| POST | `/manuscripts/{id}/proofs/approve` |  | ✔ |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/publish` |  |  |  | ✔ |  |  |  | ✔ | yes |
| GET | `/manuscripts/{id}/reviewer-suggestions` |  |  | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/revision` |  | ✔ |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/screening` |  |  | ✔ | ✔ |  |  |  |  | yes |
| POST | `/manuscripts/{id}/submit` |  | ✔ |  |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/tracker` |  | ✔ | ✔ | ✔ |  |  |  |  | read |
| POST | `/manuscripts/{id}/withdraw` |  | ✔ |  |  |  |  |  |  | yes |
| GET | `/public/articles` |  |  |  |  |  | ✔ |  |  | read |
| GET | `/public/stats` |  |  |  |  |  | ✔ |  |  | read |
| GET | `/reviews/assignments` |  |  |  |  |  |  | ✔ |  | read |
| POST | `/reviews/invitations/{token}/respond` |  |  |  |  |  | ✔ | ✔ |  | yes |
| POST | `/reviews/{id}/report` |  |  |  |  |  |  | ✔ |  | yes |

Policy roles: admin, author, editor, eic, public, reviewer, system.
