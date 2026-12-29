import fs from 'node:fs';
import path from 'node:path';

const basePath = path.resolve('public/_headers');
const outputPath = path.resolve('dist/_headers');
let content = fs.readFileSync(basePath, 'utf8');

if (process.env.PUBLIC_CF_ANALYTICS_TOKEN?.trim()) {
  content = content
    .replace("script-src 'self'", "script-src 'self' https://static.cloudflareinsights.com")
    .replace("connect-src 'self'", "connect-src 'self' https://cloudflareinsights.com");
}

fs.writeFileSync(outputPath, content, 'utf8');
console.log(`Generated ${path.relative(process.cwd(), outputPath)} response-header rules.`);
