# Sign-in, Accounts and First Setup

## 1. Parts

| Part | File |
|---|---|
| Password hash, throttle, registration switch, account rules | `auth.py` |
| Sign-in and sign-out routes, session cookie and CSRF token | `server/desktop/app.py`, `server/desktop/sessions.py` |
| Create account page | `desktop_ui/src/app/CreateAccountPage.tsx` |
| First setup | `server/desktop/setup.py`, `services/setup_commands.py`, `desktop_ui/src/app/SetupPage.tsx` |
| Opening position | `preview_opening_snapshot`, `create_opening_snapshot` in `services/commands.py` |
| Password change, account deletion, categories | `server/desktop/account.py`, `services/account_commands.py` |

## 2. Flows

- **Create an account:** `register_user` makes the username and the email lower case, checks the rules, and saves a bcrypt hash. The unique constraints of the `users` table decide when two requests race.
- **Sign in:** `login_user` counts the attempt, reads the user, and checks the password. For an unknown user it checks a dummy hash, so both answers take the same time. A correct password clears the counter.
- **First setup:** currency with its rate, monthly budget, then the opening position in EUR (cash, savings goals, term deposits, loans, holdings). `create_opening_snapshot` writes everything, the audit entries and `onboarding_complete` in one transaction, with an idempotency key. The setup is offered, not enforced: the other pages work before it is finished.

## 3. Rules

1. Password: at least 8 characters, at most 72 bytes (bcrypt ignores the rest), with a digit. `register_user` and `change_password` use the same check.
2. Username: at least 3 characters, letters, digits and underscore.
3. One error text, "Incorrect username or password", for an unknown user and for a wrong password.
4. Throttle: 5 attempts in 60 seconds for each username, in memory (`_attempts`). Do not trust `X-Forwarded-For`. `check_password` counts in the same bucket.
5. Registration: the environment variable `ALLOW_REGISTRATION` (`1/true/yes/on`), default open.
6. The opening amounts are in EUR and are not converted.

Tests: `tests/test_auth*.py`, `tests/test_desktop_*` for sign-in, setup and account, `CreateAccountPage.test.tsx`, `SetupPage.test.tsx`.

*Last verified on 2026-12-28, after the removal of the Streamlit app (NJO-19).*
