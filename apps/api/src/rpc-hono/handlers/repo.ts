import { os } from '../orpc';
import type { HonoRpcContext } from '../context';
import { mapServiceError } from '../error-mapping';

/**
 * Repo handlers. Both public: the dashboard's repo page shows them to visitors
 * who are not signed in.
 */

/**
 * Lets Vercel's CDN answer repeat GETs for the same repo for a day without
 * reaching the database. Browsers don't keep it, so closing a read again takes
 * effect with the deployment. Call it after the read: errors are not cached.
 */
function cacheForADay(context: HonoRpcContext): void {
  context.resHeaders?.set('Cache-Control', 'public, max-age=0, s-maxage=86400');
}

export const activeDeveloperHandler = os.repo.activeDeveloper.handler(
  async ({ input, context }) => {
    const res = await mapServiceError(() =>
      context.container.services.repos.getRepoActiveDevelopers(input.repo_id),
    );
    cacheForADay(context);
    return res as never;
  },
);

export const profileHandler = os.repo.profile.handler(
  async ({ input, context }) => {
    const res = await mapServiceError(() =>
      context.container.services.repos.getRepoProfile(input.repo_id),
    );
    cacheForADay(context);
    return res;
  },
);

export const repoRouter = os.repo.router({
  activeDeveloper: activeDeveloperHandler,
  profile: profileHandler,
});
