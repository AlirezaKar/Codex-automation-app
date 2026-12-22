$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    & .\node_modules\.bin\tailwindcss.cmd -i web/tailwind.input.css -o web/static/tailwind.css --minify
    if ($LASTEXITCODE -ne 0) { throw 'Tailwind build failed.' }
    Copy-Item node_modules/htmx.org/dist/htmx.min.js web/static/htmx.min.js
    Copy-Item node_modules/htmx.org/LICENSE web/static/htmx.LICENSE
    Copy-Item node_modules/swagger-ui-dist/swagger-ui-bundle.js web/static/swagger-ui-bundle.js
    Copy-Item node_modules/swagger-ui-dist/swagger-ui.css web/static/swagger-ui.css
    Copy-Item node_modules/swagger-ui-dist/LICENSE web/static/swagger-ui.LICENSE
    Copy-Item node_modules/swagger-ui-dist/NOTICE web/static/swagger-ui.NOTICE -ErrorAction SilentlyContinue
}
finally { Pop-Location }
