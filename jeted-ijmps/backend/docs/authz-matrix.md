# Authorisation matrix (generated — do not edit)

Source: `openapi.yaml` (`x-roles`, `x-audit`). Regenerate with `python tools/authz_matrix.py`.
A blank cell means **denied** (deny by default). Roles marked † are planned and not yet in `policy.json`.

| Method | Path | admin | author | editor | eic | integrity | office | production | public | reviewer | Audited |
|---|---|---|---|---|---|---|---|---|---|---|---|
| GET | `/admin/alerts` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| GET | `/admin/audit` | ✔ |  |  | ✔ | ✔ |  |  |  |  | read |
| POST | `/admin/break-glass` | ✔ |  |  |  |  |  |  |  |  | yes |
| GET | `/admin/doi-deposits` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| GET | `/admin/doi-deposits/{deposit_id}/xml` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| POST | `/admin/doi/assign-pending` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| GET | `/admin/indexing` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| PUT | `/admin/indexing` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| GET | `/admin/jobs` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| GET | `/admin/reports/quarterly` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| GET | `/admin/reports/quarterly/html` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| GET | `/admin/settings/ai` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| PUT | `/admin/settings/ai` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| PUT | `/admin/settings/deadlines` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| GET | `/admin/settings/publication` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| PUT | `/admin/settings/publication` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| GET | `/admin/tasks` | ✔ |  |  | ✔ |  |  |  |  |  | read |
| POST | `/admin/tasks` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| PATCH | `/admin/tasks/{task_id}` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| POST | `/admin/tasks/{task_id}/cancel` | ✔ |  |  | ✔ |  |  |  |  |  | yes |
| PUT | `/admin/users/{user_id}/roles` | ✔ |  |  |  |  |  |  |  |  | yes |
| POST | `/ai/invocations/{invocation_id}/decision` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| GET | `/analytics/summary` | ✔ |  | ✔ | ✔ |  |  |  |  |  | read |
| POST | `/auth/login` |  |  |  |  |  |  |  | ✔ |  | yes |
| POST | `/auth/logout` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| POST | `/auth/mfa/confirm` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| POST | `/auth/mfa/enroll` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| POST | `/auth/mfa/verify` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| GET | `/auth/orcid/callback` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| GET | `/auth/orcid/start` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| POST | `/auth/password-reset/confirm` |  |  |  |  |  |  |  | ✔ |  | yes |
| POST | `/auth/password-reset/request` |  |  |  |  |  |  |  | ✔ |  | yes |
| POST | `/auth/password/change` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | yes |
| POST | `/auth/register` |  |  |  |  |  |  |  | ✔ |  | yes |
| POST | `/auth/verify-email` |  |  |  |  |  |  |  | ✔ |  | yes |
| GET | `/files/{id}/download-url` |  | ✔ | ✔ | ✔ |  |  |  |  | ✔ | yes |
| GET | `/issues` |  |  | ✔ | ✔ |  |  | ✔ |  |  | read |
| POST | `/issues` |  |  |  | ✔ |  |  |  |  |  | yes |
| POST | `/issues/{issue_id}/publish` |  |  |  | ✔ |  |  |  |  |  | yes |
| GET | `/manuscripts` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | read |
| POST | `/manuscripts` |  | ✔ |  |  |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | read |
| PATCH | `/manuscripts/{id}` |  | ✔ |  |  |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/ai/history` |  |  | ✔ | ✔ |  |  |  |  |  | read |
| POST | `/manuscripts/{id}/ai/reference-check` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/ai/scope-hint` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/assign-editor` |  |  |  | ✔ |  |  |  |  |  | yes |
| PUT | `/manuscripts/{id}/authors` |  | ✔ |  |  |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/deadlines` |  | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | read |
| POST | `/manuscripts/{id}/deadlines/{item}/extension` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/decision` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| PUT | `/manuscripts/{id}/declarations` |  | ✔ |  |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/desk-reject` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/files` |  | ✔ |  |  |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/files/{file_id}/download` |  | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | yes |
| POST | `/manuscripts/{id}/galleys` |  |  | ✔ | ✔ |  |  | ✔ |  |  | yes |
| POST | `/manuscripts/{id}/invitations` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/invitations/{aid}/cancel` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/messages` |  | ✔ | ✔ | ✔ |  | ✔ |  |  |  | read |
| POST | `/manuscripts/{id}/messages` |  | ✔ | ✔ | ✔ |  | ✔ |  |  |  | yes |
| GET | `/manuscripts/{id}/production` |  | ✔ | ✔ | ✔ |  |  | ✔ |  |  | read |
| POST | `/manuscripts/{id}/production/{step}` |  |  | ✔ | ✔ |  |  | ✔ |  |  | yes |
| POST | `/manuscripts/{id}/proofs/approve` |  | ✔ |  |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/publish` |  |  |  | ✔ |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/return-to-author` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/reviewer-suggestions` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/reviews` |  |  | ✔ | ✔ |  |  |  |  |  | read |
| POST | `/manuscripts/{id}/revision` |  | ✔ |  |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/screening` |  |  | ✔ | ✔ |  | ✔ |  |  |  | yes |
| POST | `/manuscripts/{id}/submit` |  | ✔ |  |  |  |  |  |  |  | yes |
| POST | `/manuscripts/{id}/to-decision` |  |  | ✔ | ✔ |  |  |  |  |  | yes |
| GET | `/manuscripts/{id}/tracker` |  | ✔ | ✔ | ✔ | ✔ | ✔ |  |  |  | read |
| POST | `/manuscripts/{id}/withdraw` |  | ✔ |  |  |  |  |  |  |  | yes |
| GET | `/me` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | read |
| GET | `/meta` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/notifications` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | read |
| POST | `/notifications/read-all` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | own inbox |
| POST | `/notifications/{nid}/read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |  | ✔ | own inbox |
| GET | `/oai` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/articles` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/articles/{article_id}` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/articles/{article_id}/cite/{fmt}` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/articles/{article_id}/galley/{kind}` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/articles/{article_id}/html` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/issues` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/public/stats` |  |  |  |  |  |  |  | ✔ |  | read |
| GET | `/reviews/assignments` |  |  |  |  |  |  |  |  | ✔ | read |
| POST | `/reviews/invitations/preview` |  |  |  |  |  |  |  | ✔ | ✔ | read |
| POST | `/reviews/invitations/respond` |  |  |  |  |  |  |  | ✔ | ✔ | yes |
| GET | `/reviews/{id}` |  |  |  |  |  |  |  |  | ✔ | read |
| GET | `/reviews/{id}/files/{file_id}/download` |  |  |  |  |  |  |  |  | ✔ | read |
| POST | `/reviews/{id}/report` |  |  |  |  |  |  |  |  | ✔ | yes |
| GET | `/tasks/mine` | ✔ |  | ✔ | ✔ | ✔ | ✔ | ✔ |  |  | read |
| POST | `/tasks/{task_id}/complete` | ✔ |  | ✔ | ✔ | ✔ | ✔ | ✔ |  |  | yes |

Policy roles: admin, author, editor, eic, integrity, office, production, public, reviewer, system.
