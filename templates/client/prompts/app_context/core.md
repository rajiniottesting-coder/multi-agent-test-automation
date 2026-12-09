# Application under test - <Your application>

<One paragraph: what the application does and who uses it.>

- URL: <base URL, the same as app_under_test.base_url in config/config.yaml>
- <Where login happens, and where a user lands after it.>

## Test data

<Whose data a test may change, and whether it survives the run. Say whether a
test can create its own starting state (a fresh account, an emptied cart) or
must assert relatively (the item this test added is there).>

## Known test identities

<One line per login role the feature files name; the credentials themselves
live in .env / CI secrets as APP_USER_<ROLE> and APP_PASSWORD - never here.>

## Behaviour the tests must respect

<Rules a test writer would otherwise get wrong: redirects, confirmation
dialogs, data the site resets, pages that need a login.>

<!-- More modules: prompts/app_context/<component>.md, one per tracker Component
     (config/config.yaml components:). Agent 1 and Agent 2 read core.md always
     and a module when the story carries its Component. -->
