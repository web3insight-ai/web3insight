import { z } from 'zod';

// Kept for back-compat with imports elsewhere — not actually what
// `repo/activeDeveloper` returns. The contract used to claim its `list`
// items were `{repo_id}` rows; in reality the service streams the contents
// of the `data.repos.active_developers` JSONB column, which today is a
// time-series of `{month, developers}` points and may evolve.
export const GithubRepoSchema = z.object({}).loose();

// Both answers below are public, so they name every field they give out: the
// stored rows hold more, and zod drops what is not listed here.
export const RepoActiveDevSchema = z.object({
  list: z.array(z.object({ month: z.string(), developers: z.number() })),
});

export const RepoProfileSchema = z.object({
  repo_name: z.string(),
  description: z.string().nullable(),
  language: z.string().nullable(),
  homepage: z.string().nullable(),
  topics: z.array(z.string()),
  star_count: z.number(),
  forks_count: z.number(),
  open_issues_count: z.number(),
});
