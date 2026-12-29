$ErrorActionPreference = 'Stop'
$paths = git diff --cached --name-only
foreach ($path in $paths) {
  if ($path -match '(^|/)(\.env(?!\.example)(\..*)?|data/drafts|parser/data|parser/drafts|parser/inbox)(/|$)|\.(db|sqlite3?|pem|key)$') {
    throw "Blocked staged private path: $path"
  }
}
