import { Controller, Get, Res } from '@nestjs/common';
import { Response } from 'express';
import { Connection } from '@temporalio/client';
import { socialIntegrationList } from '@gitroom/nestjs-libraries/integrations/integration.manager';
import { emailQueues } from '@gitroom/nestjs-libraries/temporal/email.queues';
import { createQueueObserver } from '@gitroom/nestjs-libraries/temporal/lite-queue-observer';


@Controller('health')
export class HealthController {
  private readonly observeQueues = createQueueObserver();
  // Internal orchestrator diagnostic. No credentials, identities or workflow IDs.
  // Not a replacement for the existing namespace liveness check.
  @Get('/queues')
  async getQueueStatus(@Res() res: Response) {
    if (process.env.CONTENT_OS_LITE !== 'true' || process.env.CONTENT_OS_LITE_QUEUE_HEALTH !== 'true') {
      return res.status(404).json({ status: 'disabled' });
    }
    try {
      const queues = [...new Set(['main', ...Object.values(emailQueues).map(q => q.taskQueue),
        ...socialIntegrationList.filter(p => !p.identifier.includes('-')).map(p => p.identifier)])];
      const result = await this.observeQueues(queues, async inspect => {
        const connection = await Connection.connect({
          address: process.env.TEMPORAL_ADDRESS || 'localhost:7233',
          ...(process.env.TEMPORAL_TLS === 'true' ? { tls: true } : {}),
          ...(process.env.TEMPORAL_API_KEY ? { apiKey: process.env.TEMPORAL_API_KEY } : {}),
          connectTimeout: '3s',
        });
        try {
          return await inspect(async (id, kind) => {
            const result = await connection.withDeadline(Date.now() + 1500, () =>
              connection.workflowService.describeTaskQueue({
                namespace: process.env.TEMPORAL_NAMESPACE || 'default',
                taskQueue: { name: id },
                taskQueueType: kind === 'workflow' ? 1 : 2,
              }));
            return Array.isArray(result.pollers) ? result.pollers.length : null;
          });
        } finally { await connection.close().catch(() => {}); }
      });
      return res.status(result.status === 'observed' ? 200 : 503).json(result);
    } catch {
      return res.status(503).json({ status: 'unknown', complete: false, applyEnabled: false });
    }
  }

  @Get('/status')
  async getHealthStatus(@Res() res: Response) {
    let connection: Connection | undefined;
    try {
      const address = process.env.TEMPORAL_ADDRESS || 'localhost:7233';
      connection = await Connection.connect({
        address,
        ...(process.env.TEMPORAL_TLS === 'true' ? { tls: true } : {}),
        ...(process.env.TEMPORAL_API_KEY
          ? { apiKey: process.env.TEMPORAL_API_KEY }
          : {}),
      });

      const namespace = process.env.TEMPORAL_NAMESPACE || 'default';
      await Promise.race([
        connection.workflowService.describeNamespace({ namespace }),
        new Promise((_, reject) =>
          setTimeout(() => reject(new Error('timeout')), 10000)
        ),
      ]);
      return res.status(200).json({ status: 'ok' });
    } catch {
      return res.status(500).json({ status: 'error' });
    } finally {
      await connection?.close().catch(() => {});
    }
  }
}
