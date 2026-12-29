import { beforeEach, describe, expect, it } from 'vitest';
import { drizzle } from 'drizzle-orm/pg-proxy';
import { createApp } from '@/app/create-app';
import type { Container } from '@/app/container';
import type { DbClient } from '@/db/client';
import { ReposService } from '@/services/repos.service';

const MONTHS = '/v1/repos/active/developer';
const PROFILE = '/v1/repos/profile';

/** Rows of data.repos by repo_id; `api` is GitHub's answer to our own token. */
const rows: Record<string, Record<string, unknown>> = {
  '365': {
    repo_id: '365',
    repo_name: 'old-owner/geth',
    active_developers: [
      { month: '2026-01', developers: 31, logins: ['karalabe'] },
      { month: '2026-02', developers: 6, logins: ['fjl'] },
    ],
    api: {
      id: 365,
      node_id: 'MDEwOlJlcG9zaXRvcnkzNjU=',
      name: 'go-ethereum',
      full_name: 'ethereum/go-ethereum',
      private: false,
      owner: { id: 6250754, login: 'ethereum', type: 'Organization' },
      html_url: 'https://github.com/ethereum/go-ethereum',
      description: 'Go implementation of the Ethereum protocol',
      language: 'Go',
      homepage: 'https://geth.ethereum.org',
      topics: ['ethereum', 'p2p'],
      stargazers_count: 50611,
      watchers_count: 50611,
      forks_count: 21700,
      open_issues_count: 312,
      permissions: { admin: false, push: false, pull: true },
      temp_clone_token: '',
      visibility: 'public',
    },
    api_updated_at: '2026-02-07 10:49:02.636+00',
    created_at: '2025-01-01 00:00:00+00',
    custom_marks: { Ethereum: 9 },
    upstream_marks: { Ethereum: 5 },
    star_history: {},
    indexed: true,
  },
  '366': {
    repo_id: '366',
    repo_name: 'someone/bare',
    active_developers: [],
    api: {
      full_name: 'someone/bare',
      description: null,
      language: null,
      homepage: null,
      topics: [],
      stargazers_count: 0,
      forks_count: 0,
      open_issues_count: 0,
    },
  },
};

let reads: string[] = [];
beforeEach(() => {
  reads = [];
});

// Runs the service's real query and answers it from `rows`.
const db = drizzle((text, params) => {
  const id = String(params[0]);
  reads.push(id);
  const columns = [...text.split(' from ')[0].matchAll(/"(\w+)"/g)];
  const row = rows[id];
  return Promise.resolve({
    rows: row ? [columns.map(([, name]) => row[name])] : [],
  });
}) as unknown as DbClient;

const app = createApp({
  // No GitHub client: a read that reached for our quota would answer 500.
  container: {
    services: {
      repos: new ReposService(db, undefined as never, undefined as never),
    },
  } as unknown as Container,
  jwtSecret: 'test-secret',
});

describe('repo reads without a login', () => {
  it('gives the monthly developer counts and nothing else', async () => {
    const res = await app.request(`${MONTHS}?repo_id=365`);
    expect(res.status).toBe(200);
    expect(await res.json()).toStrictEqual({
      list: [
        { month: '2026-01', developers: 31 },
        { month: '2026-02', developers: 6 },
      ],
    });
  });

  it('gives eight profile fields and nothing else from the stored copy', async () => {
    const res = await app.request(`${PROFILE}?repo_id=365`);
    expect(res.status).toBe(200);
    expect(await res.json()).toStrictEqual({
      repo_name: 'ethereum/go-ethereum',
      description: 'Go implementation of the Ethereum protocol',
      language: 'Go',
      homepage: 'https://geth.ethereum.org',
      topics: ['ethereum', 'p2p'],
      star_count: 50611,
      forks_count: 21700,
      open_issues_count: 312,
    });
  });

  it('answers for a repo whose author filled in nothing', async () => {
    const res = await app.request(`${PROFILE}?repo_id=366`);
    expect(res.status).toBe(200);
    expect(await res.json()).toStrictEqual({
      repo_name: 'someone/bare',
      description: null,
      language: null,
      homepage: null,
      topics: [],
      star_count: 0,
      forks_count: 0,
      open_issues_count: 0,
    });
  });

  it.each([MONTHS, PROFILE])('%s: 404 for a repo we lack', async (path) => {
    const res = await app.request(`${path}?repo_id=999`);
    expect(res.status).toBe(404);
    expect(res.headers.get('cache-control')).toBeNull();
  });
});

describe('one repo per request', () => {
  it.each(
    [MONTHS, PROFILE].flatMap((path) =>
      [
        'repo_id=365&repo_id=366',
        'repo_id[]=365&repo_id[]=366',
        'repo_id=365,366',
        '',
      ].map((query) => [path, query]),
    ),
  )('%s?%s is refused', async (path, query) => {
    const res = await app.request(`${path}?${query}`);
    expect(res.status).toBe(400);
    expect(reads).toEqual([]);
  });

  it.each(['activeDeveloper', 'profile'])(
    'rpc repo/%s refuses a list of ids',
    async (procedure) => {
      const res = await app.request(`/rpc/repo/${procedure}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ json: { repo_id: [365, 366] } }),
      });
      expect(res.status).toBe(400);
      expect(reads).toEqual([]);
    },
  );
});

describe('caching', () => {
  const input = encodeURIComponent(JSON.stringify({ json: { repo_id: 365 } }));

  it.each([
    `${MONTHS}?repo_id=365`,
    `${PROFILE}?repo_id=365`,
    `/rpc/repo/activeDeveloper?data=${input}`,
    `/rpc/repo/profile?data=${input}`,
  ])('the CDN may keep %s for a day, browsers may not', async (url) => {
    const res = await app.request(url);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe(
      'public, max-age=0, s-maxage=86400',
    );
    expect(reads).toEqual(['365']);
  });
});
