import { Mastra } from '@mastra/core/mastra';
import { ConsoleLogger } from '@mastra/core/logger';
import { getMastraStore } from '@gitroom/nestjs-libraries/chat/mastra.store';
import { createSingleFlight } from '@gitroom/nestjs-libraries/chat/lite-single-flight';
import { Injectable } from '@nestjs/common';
import { LoadToolsService } from '@gitroom/nestjs-libraries/chat/load.tools.service';

@Injectable()
export class MastraService {
  private static readonly instance = createSingleFlight<Mastra>();
  constructor(private _loadToolsService: LoadToolsService) {}
  async mastra() {
    return MastraService.instance.get(async () => new Mastra({
      storage: getMastraStore(),
      agents: { postiz: await this._loadToolsService.agent() },
      logger: new ConsoleLogger({ level: 'info' }),
    }));
  }
}
