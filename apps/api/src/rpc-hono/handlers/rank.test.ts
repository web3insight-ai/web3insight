import { describe, expect, it } from 'vitest';
import { createApp } from '@/app/create-app';
import type { Container } from '@/app/container';
import { CacheService } from '@/services/cache.service';
import { RankService } from '@/services/rank.service';

const repo = {
  repo_id: 1,
  repo_name: 'ethereum/go-ethereum',
  star_count: 50000,
};
const rows: Record<string, { list: object[] }> = {
  'eco_rank/ALL': {
    list: [
      {
        eco_name: 'Ethereum',
        actors_total: 10,
        actors_core_total: 2,
        actors_new_total: 1,
        repos_total: 5,
        kind: 'Public Chain',
      },
    ],
  },
  'repo_star_rank/ALL': { list: [{ ...repo, contributor_count: 900 }] },
  'repo_star_rank_7d/ALL': { list: [{ ...repo, star_growth_7d: 70 }] },
  'repo_dev_rank_7d/ALL': { list: [{ ...repo, dev_7_day: 12 }] },
  'actor_score_rank/ALL': {
    list: [
      {
        actor_id: 7,
        actor_login: 'karalabe',
        total_score: 40,
        total_commit_count: 40,
        top_repos: [{ repo_id: 1, repo_name: repo.repo_name, score: 40 }],
      },
    ],
  },
};

class SeededCache extends CacheService {
  constructor() {
    super(undefined as never);
  }
  override get(key: string, ecoName = 'ALL') {
    const data = rows[`${key}/${ecoName}`];
    return Promise.resolve(
      data && {
        cache_key: key,
        eco_name: ecoName,
        cache_data: data,
        created_at: '2026-02-07T11:39:00.000Z',
      },
    ) as never;
  }
}

const cache = new SeededCache();
const app = createApp({
  // Only the services a rank read reaches; a guarded procedure that got past
  // its login check would hit a missing service and answer 500, not 401.
  container: {
    services: {
      cache,
      rank: new RankService(
        undefined as never,
        cache,
        undefined as never,
        undefined as never,
      ),
    },
  } as unknown as Container,
  jwtSecret: 'test-secret',
});

describe('rank lists', () => {
  it.each([
    ['/v1/ecosystems/top', 'eco_rank/ALL'],
    ['/v1/repos/top?eco_name=ALL', 'repo_star_rank/ALL'],
    ['/v1/repos/top/7d?eco_name=ALL', 'repo_star_rank_7d/ALL'],
    ['/v1/repos/top/dev/7d?eco_name=ALL', 'repo_dev_rank_7d/ALL'],
    ['/v1/actors/top?eco_name=ALL', 'actor_score_rank/ALL'],
  ])('%s answers without a login', async (path, row) => {
    const res = await app.request(path);
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject(rows[row]);
  });

  it('answers a caller whose service token no longer verifies', async () => {
    const res = await app.request('/v1/ecosystems/top', {
      headers: { Authorization: 'Bearer expired.or.foreign' },
    });
    expect(res.status).toBe(200);
  });
});

describe('procedures that spend our quota or touch accounts', () => {
  it.each([
    ['GET', '/v1/proxy/users'],
    ['GET', '/v1/admin/ecosystems'],
    ['GET', '/v1/auth/user'],
    ['GET', '/v1/repos/active/developer?repo_id=1'],
    ['POST', '/v1/donate/repos'],
  ])('%s %s still needs a login', async (method, path) => {
    const res = await app.request(path, {
      method,
      ...(method === 'POST' && {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repo_full_name: 'ethereum/go-ethereum' }),
      }),
    });
    expect(res.status).toBe(401);
  });
});
