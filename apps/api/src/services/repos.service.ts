import { Workbook } from 'exceljs';
import { isAbsolute, join, parse } from 'path';
import {
  and,
  asc,
  count,
  desc,
  eq,
  ilike,
  inArray,
  sql,
  type SQL,
} from 'drizzle-orm';
import type { DbClient } from '@/db/client';
import { data_repos } from '@/db/schema';
import { first } from '@/db/helpers';
import type {
  TokenPoolService,
  RepoContributor,
  RepoInfo,
} from '@/services/token-pool.service';
import type { GithubService } from '@/services/github.service';
import { ECO_ALL } from '@/data/dto/data.dto';
import {
  type BaseIdReqAndResDto,
  DirectionEnum,
  GetReposMarkResDto,
  RepoActiveDevDto,
  type RepoMarkDto,
  type ReposCustomMarkReqDto,
  ReposOrderEnum,
  type ReposOrderReqDto,
  SucessResDto,
} from '@/api/dto/api.dto';
import { chunkArray } from '@/helper';
import { logger } from '@/app/logger';

const log = logger.child({ service: 'repos' });

/**
 * Pure-class port of data/services/repos.services.ts. NestJS NotFoundException
 * → plain Error; Console @Command decorators stripped.
 */
export class ReposService {
  private readonly contributorPageSize = 100;
  private readonly contributorMaxRetries = 3;
  private readonly contributorCsvFields = [
    'login',
    'id',
    'node_id',
    'avatar_url',
    'gravatar_id',
    'url',
    'html_url',
    'followers_url',
    'following_url',
    'gists_url',
    'starred_url',
    'subscriptions_url',
    'organizations_url',
    'repos_url',
    'events_url',
    'received_events_url',
    'type',
    'user_view_type',
    'site_admin',
    'contributions',
  ];

  constructor(
    private readonly db: DbClient,
    private readonly tokenPoolService: TokenPoolService,
    private readonly githubService: GithubService,
  ) {}

  async getReposByEcoName(params: ReposOrderReqDto) {
    const conditions: SQL[] = [];
    if (params.eco_name !== ECO_ALL) {
      // Reason: Drizzle's `sql` template can't embed a literal '?' (collides
      // with pg parameter binding), so we use the function form of the JSONB
      // key-exists operator instead — semantically identical to `col ? key`.
      conditions.push(
        sql`jsonb_exists(${data_repos.upstream_marks}, ${params.eco_name})`,
      );
    }

    if (params.search && params.search !== '') {
      conditions.push(ilike(data_repos.repo_name, `%${params.search}%`));
    }

    const whereClause = conditions.length ? and(...conditions) : undefined;

    const totalRows = await this.db
      .select({ total: count(data_repos.repo_id) })
      .from(data_repos)
      .where(whereClause);

    const direction = params.direction === DirectionEnum.DESC ? desc : asc;
    let listQuery = this.db
      .select()
      .from(data_repos)
      .where(whereClause)
      .$dynamic();

    if (params.order === ReposOrderEnum.ID) {
      listQuery = listQuery.orderBy(direction(data_repos.repo_id));
    }

    if (params.order === ReposOrderEnum.ORG) {
      listQuery = listQuery.orderBy(direction(data_repos.repo_name));
    }

    const find = await listQuery.offset(params.skip).limit(params.take);

    const list: RepoMarkDto[] = find.map((item) => ({
      repo_id: item.repo_id as unknown as number,
      repo_name: item.repo_name ?? '',
      upstream_marks: item.upstream_marks as object,
      custom_marks: item.custom_marks as object,
    }));

    const res = new GetReposMarkResDto();
    res.list = list;
    res.total = Number(totalRows[0].total);

    return res;
  }

  async markRepo(param: BaseIdReqAndResDto, body: ReposCustomMarkReqDto) {
    const repo = await first(
      this.db
        .select()
        .from(data_repos)
        .where(eq(data_repos.repo_id, String(param.id)))
        .limit(1),
    );
    if (!repo) {
      throw new Error(`Repo with id ${param.id} not found`);
    }
    const custom_marks = (repo.custom_marks ?? {}) as Record<string, unknown>;
    custom_marks[body.eco_name] = body.mark;
    await this.db
      .update(data_repos)
      .set({
        custom_marks,
      })
      .where(eq(data_repos.repo_id, String(param.id)));
    return (new SucessResDto().sucess = true);
  }

  async getRepoInfo(list: number[]): Promise<RepoInfo[]> {
    const results: RepoInfo[][] = [];
    const repoIdentifiers: number[] = [];
    const db = await this.db
      .select()
      .from(data_repos)
      .where(
        inArray(
          data_repos.repo_id,
          list.map((id) => String(id)),
        ),
      );

    for (const repo of db) {
      if (
        new Date(repo.api_updated_at) >
          new Date(Date.now() - 24 * 60 * 60 * 1000) ||
        new Date(repo.created_at) < new Date(repo.api_updated_at)
      ) {
        results.push([repo.api as RepoInfo]);
      } else {
        repoIdentifiers.push(Number(repo.repo_id));
      }
    }

    const repoBatches = chunkArray(repoIdentifiers, 20);
    for (const batch of repoBatches) {
      const batchResults = await Promise.all(
        batch.map(async (repoIdentifier) => {
          try {
            const client = await this.tokenPoolService.getClient();
            const { data } = await client.request(
              'GET /repositories/{repo_id}',
              {
                repo_id: repoIdentifier,
              },
            );
            return data as RepoInfo;
          } catch (e) {
            log.warn(
              'failed to fetch repo from github, falling back to db cache',
              {
                repoIdentifier,
                err: e instanceof Error ? e.message : String(e),
              },
            );
            const apiRow = await first(
              this.db
                .select({ api: data_repos.api })
                .from(data_repos)
                .where(eq(data_repos.repo_id, String(repoIdentifier)))
                .limit(1),
            );
            if (apiRow && apiRow.api) {
              return apiRow.api as RepoInfo;
            }
            throw new Error(
              `Repo with id ${repoIdentifier} not found in API or database`,
              { cause: e },
            );
          }
        }),
      );
      results.push(batchResults);

      await this.db.transaction(async (trx) =>
        Promise.all(
          batchResults.map((repo) =>
            trx
              .update(data_repos)
              .set({
                repo_id: String(repo.id),
                api: repo,
                api_updated_at: new Date().toISOString(),
              })
              .where(eq(data_repos.repo_id, String(repo.id))),
          ),
        ),
      );
    }
    const repoInfo = results.flat();

    return repoInfo;
  }

  async getRepoCommitUsers(repoList: string[]): Promise<RepoContributor[]> {
    const normalized = repoList
      .map((repo) => this.githubService.normalizeRepoFullName(repo))
      .filter((repo): repo is string => !!repo);
    const uniqueRepos = Array.from(new Set(normalized));
    const contributors = new Map<string, RepoContributor>();

    for (const repoFullName of uniqueRepos) {
      const [owner, repo] = repoFullName.split('/');
      if (!owner || !repo) {
        continue;
      }

      let page = 1;
      while (true) {
        const data = await this.fetchContributorsPage(owner, repo, page);
        if (!data || data.length === 0) {
          break;
        }

        for (const contributor of data) {
          const key = contributor.id
            ? contributor.id.toString()
            : contributor.login;
          if (!key || contributors.has(key)) {
            continue;
          }
          contributors.set(key, contributor);
        }

        if (data.length < this.contributorPageSize) {
          break;
        }
        page += 1;
      }
    }

    return Array.from(contributors.values());
  }

  private async fetchContributorsPage(
    owner: string,
    repo: string,
    page: number,
  ): Promise<RepoContributor[] | null> {
    for (let attempt = 0; attempt <= this.contributorMaxRetries; attempt += 1) {
      try {
        const client = await this.tokenPoolService.getClient();
        const response = await client.rest.repos.listContributors({
          owner,
          repo,
          per_page: this.contributorPageSize,
          page,
        });
        return response.data;
      } catch (error) {
        if (this.githubService.isRepoNotFound(error)) {
          return null;
        }
        if (
          this.githubService.isRetryableNetworkError(error) &&
          attempt < this.contributorMaxRetries
        ) {
          continue;
        }
        log.warn('failed to fetch contributors', {
          owner,
          repo,
          err: error instanceof Error ? error.message : String(error),
        });
        return null;
      }
    }
    return null;
  }

  /** Exposed for the Cron/Inngest CSV export job (replaces github:repos:contributors:file CLI). */
  async exportContributorsToCsv(filePath: string) {
    const repoInputs = await this.loadReposFromFile(filePath);
    if (repoInputs.length === 0) {
      log.info('no repositories found in file', { filePath });
      return 0;
    }
    const outputPath = this.getContributorsCsvPath(filePath);
    const normalized = repoInputs
      .map((repo) => this.githubService.normalizeRepoFullName(repo))
      .filter((repo): repo is string => !!repo);
    const uniqueRepos = Array.from(new Set(normalized));

    const workbook = new Workbook();
    const sheet = workbook.addWorksheet('contributors');
    sheet.addRow([...this.contributorCsvFields, 'repo']);

    let rowCount = 0;
    for (const repoFullName of uniqueRepos) {
      const [owner, repo] = repoFullName.split('/');
      if (!owner || !repo) {
        continue;
      }

      let page = 1;
      while (true) {
        const data = await this.fetchContributorsPage(owner, repo, page);
        if (!data || data.length === 0) {
          break;
        }

        for (const contributor of data) {
          sheet.addRow(this.buildContributorRow(contributor, repoFullName));
          rowCount += 1;
        }

        if (data.length < this.contributorPageSize) {
          break;
        }
        page += 1;
      }
    }

    await workbook.csv.writeFile(outputPath);
    log.info('contributors exported to csv', { rowCount, outputPath });
    return rowCount;
  }

  private async loadReposFromFile(filePath: string): Promise<string[]> {
    const workbook = new Workbook();
    const resolvedPath = isAbsolute(filePath)
      ? filePath
      : join(process.cwd(), filePath);
    const lowerPath = resolvedPath.toLowerCase();

    if (lowerPath.endsWith('.csv')) {
      await workbook.csv.readFile(resolvedPath);
    } else if (lowerPath.endsWith('.xlsx')) {
      await workbook.xlsx.readFile(resolvedPath);
    } else {
      throw new Error('Unsupported file type. Use .csv or .xlsx');
    }

    const sheet = workbook.worksheets[0];
    if (!sheet) {
      return [];
    }

    const repos: string[] = [];
    sheet.eachRow((row, index) => {
      const value = String(row.getCell(1).text ?? '').trim();
      if (!value) {
        return;
      }
      const lowerValue = value.toLowerCase();
      if (
        index === 1 &&
        ['repo', 'repo_name', 'repository', 'url', 'repo_url'].includes(
          lowerValue,
        )
      ) {
        return;
      }
      repos.push(value);
    });

    return repos;
  }

  private getContributorsCsvPath(filePath: string) {
    const info = parse(filePath);
    const dir = info.dir || process.cwd();
    return join(dir, `${info.name}.contributors.csv`);
  }

  private buildContributorRow(
    contributor: RepoContributor,
    repoFullName: string,
  ) {
    const row = this.contributorCsvFields.map(
      (field) => (contributor as Record<string, unknown>)[field] ?? '',
    );
    row.push(repoFullName);
    return row;
  }

  async getRepoActiveDevelopers(repoId: number): Promise<RepoActiveDevDto> {
    const repo = await first(
      this.db
        .select({ active_developers: data_repos.active_developers })
        .from(data_repos)
        .where(eq(data_repos.repo_id, String(repoId)))
        .limit(1),
    );
    if (!repo) {
      throw new Error(`Repo with id ${repoId} not found`);
    }
    const activeDevelopers = repo.active_developers;

    const res = new RepoActiveDevDto();
    res.list = activeDevelopers as [];
    return res;
  }

  /**
   * Reads the copy of GitHub's answer the sync jobs stored, never GitHub
   * itself: anyone may call this, and a live read would spend our quota.
   */
  async getRepoProfile(repoId: number) {
    const row = await first(
      this.db
        .select({ api: data_repos.api })
        .from(data_repos)
        .where(eq(data_repos.repo_id, String(repoId)))
        .limit(1),
    );
    if (!row?.api) {
      throw new Error(`Repo with id ${repoId} not found`);
    }
    const repo = row.api as RepoInfo;
    return {
      repo_name: repo.full_name,
      description: repo.description,
      language: repo.language,
      homepage: repo.homepage,
      topics: repo.topics ?? [],
      star_count: repo.stargazers_count,
      forks_count: repo.forks_count,
      open_issues_count: repo.open_issues_count,
    };
  }
}
