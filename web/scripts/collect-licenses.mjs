import { execSync } from 'node:child_process'
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const directories = execSync('npm ls --omit=dev --all --parseable', { encoding: 'utf8' })
  .trim()
  .split(/\r?\n/)
  .slice(1)

const notices = directories.sort().map((directory) => {
  const { name, version, license } = JSON.parse(readFileSync(join(directory, 'package.json'), 'utf8'))
  const files = readdirSync(directory, { withFileTypes: true }).filter((item) =>
    item.isFile() && /^(licen[cs]e|copying|notice)(\.|$)/i.test(item.name),
  )
  return [
    `${name} ${version} (${license ?? 'see package'})`,
    ...files.map((item) => readFileSync(join(directory, item.name), 'utf8').trim()),
  ].join('\n\n')
})

writeFileSync('dist/THIRD_PARTY_LICENSES.txt', notices.join('\n\n-----\n\n') + '\n')
