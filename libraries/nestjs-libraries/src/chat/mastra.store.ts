import { PostgresStore } from '@mastra/pg';

// Allocate the optional AI store only when first requested.
let pStore: PostgresStore | undefined;
export function getMastraStore() {
  return pStore ??= new PostgresStore({
    id: 'postiz-store',
    connectionString: process.env.DATABASE_URL!,
  });
}
