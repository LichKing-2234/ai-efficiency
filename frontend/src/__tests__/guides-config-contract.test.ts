import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * This repository is public and ships to self-hosted deployments. Operator
 * links (walkthroughs, download pages, internal portals) must come from
 * `guides.*` configuration — Helm values → env → config → /auth/me — and never
 * be typed into source. #535 cleaned up the first batch of leaked hosts; this
 * test keeps the next one from landing.
 */
const SOURCE_ROOT = join(__dirname, '..')

/** Files that legitimately embed URLs. */
const ALLOWED_URL_FILES = new Set([
  // Public upstream endpoints the app itself calls.
  'utils/userSetupReview.ts',
  'locales/zh-CN.ts',
  'locales/en-US.ts',
])

/** URLs that may appear in source: public, non-operator, and harmless if leaked. */
const ALLOWED_HOSTS = [
  'example.com',
  'example.org',
  'localhost',
  '127.0.0.1',
  'api.github.com',
  'raw.githubusercontent.com',
  'github.com',
  'json.schemastore.org',
  'api.deepseek.com',
  'deepseek-harness.github.io',
  'ccswitch.io',
  'qoder.com',
  'agora.io',
  // Placeholder text in an input hint, not a real destination.
  'bitbucket.host',
]

/** Registered guide keys: every operator link must be configurable through these. */
const GUIDE_KEYS = ['ccswitch', 'dsh', 'qoder', 'ccswitch_download']

function sourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) {
      if (entry === 'node_modules' || entry === 'dist') continue
      out.push(...sourceFiles(full))
      continue
    }
    if (/\.(ts|vue)$/.test(entry) && !entry.includes('.test.')) out.push(full)
  }
  return out
}

function allowedHost(host: string) {
  return ALLOWED_HOSTS.some((item) => host === item || host.endsWith(`.${item}`))
}

describe('operator links stay configurable', () => {
  it('keeps every non-public URL out of the shipped source', () => {
    const offenders: string[] = []
    for (const file of sourceFiles(SOURCE_ROOT)) {
      const rel = relative(SOURCE_ROOT, file)
      const text = readFileSync(file, 'utf8')
      for (const match of text.matchAll(/https?:\/\/([a-zA-Z0-9.-]+)/g)) {
        const host = match[1]
        if (allowedHost(host)) continue
        offenders.push(`${rel}: ${host}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('never hardcodes a guide URL in the snippet builders', () => {
    const text = readFileSync(join(SOURCE_ROOT, 'utils/userSetupReview.ts'), 'utf8')
    // Guide URLs arrive as parameters; the only literal hosts left are upstream docs.
    expect(text).not.toContain('static-spaces')
    expect(text).not.toContain('confluence')
    expect(text).toContain('buildDshGuideSnippet')
    expect(text).toContain('buildQoderStepsSnippet')
  })

  it('exposes every registered guide key through the shared type and config', () => {
    const types = readFileSync(join(SOURCE_ROOT, 'types/index.ts'), 'utf8')
    const config = readFileSync(
      join(SOURCE_ROOT, '../../backend/internal/config/config.go'),
      'utf8',
    )
    for (const key of GUIDE_KEYS) {
      expect(types).toContain(`${key}?: GuideLinkEntry`)
      expect(config).toContain(`mapstructure:"${key}"`)
    }
  })
})
