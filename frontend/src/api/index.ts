import { createExtras } from './extras';
import { getJson, httpCore, isUnavailable, postJson } from './http';
import { answerQuestion } from './mock/ask';
import { createMockExtras } from './mock/extras';
import { mockCore } from './mock/core';
import { mockSummary } from './mock/summary';
import { DATA_SOURCE } from './mode';
import type { CoreApi, ExtrasApi, ShelfSummaryApi } from './source';
import { staticCore, staticExtras, staticFieldTimeline, staticSummary } from './static';
import { fetchSummary } from './summary';
import { fetchFieldTimeline, mockFieldTimeline } from './timeline';

const CORE_BY_SOURCE = { api: httpCore, static: staticCore, mocks: mockCore } as const;
const SUMMARY_BY_SOURCE = { api: fetchSummary, static: staticSummary, mocks: mockSummary } as const;
const TIMELINE_BY_SOURCE = {
  api: fetchFieldTimeline,
  static: staticFieldTimeline,
  mocks: mockFieldTimeline,
} as const;

/** Production, ownership, reported quarters and the shelf summary: live API, static snapshot or
 * mocks (mode.ts). */
export const core: CoreApi & ShelfSummaryApi = {
  ...CORE_BY_SOURCE[DATA_SOURCE],
  summary: SUMMARY_BY_SOURCE[DATA_SOURCE],
  fieldTimeline: TIMELINE_BY_SOURCE[DATA_SOURCE],
};

const mockExtras = createMockExtras(core);
const httpExtras = createExtras(getJson, postJson);

const AI_OFF = 'llm_not_configured';

/**
 * Without an AI key (or with the AI or the read-only role down) the prepared examples answer
 * instead, each marked with the reason. The server is asked once whether Ask is set up, so a
 * server without a key never gets a question it can only refuse with a 503; if that check
 * itself fails, or the AI goes down later, the 503 from Ask says the same. A missing key will
 * not appear mid-session, so after the first such answer Ask stops asking. Any other error
 * stays an error.
 */
export function withAskPreview(api: ExtrasApi): ExtrasApi {
  let aiOff = false;
  let checked: Promise<void> | null = null;
  const check = () =>
    (checked ??= api.askStatus().then(
      (status) => {
        aiOff = !status.available && status.code === AI_OFF;
      },
      () => undefined,
    ));
  return {
    ...api,
    async ask(question) {
      await check();
      if (aiOff) return answerQuestion(question, 'aiOff');
      try {
        return await api.ask(question);
      } catch (error) {
        if (!isUnavailable(error)) throw error;
        aiOff = error.code === AI_OFF;
        return answerQuestion(question, aiOff ? 'aiOff' : 'unavailable');
      }
    },
  };
}

/** The live API for everything. */
const liveExtras = withAskPreview(httpExtras);

/**
 * The static demo: the public extras from the exported files, the rest (share prices, the
 * scenario model, Ask) from the mock layer, badged as sample (mode.ts, STATIC_REAL_EXTRAS).
 */
const demoExtras: ExtrasApi = {
  ...mockExtras,
  fieldForecast: (id) => staticExtras.fieldForecast(id),
  nowcasts: () => staticExtras.nowcasts(),
  startups: () => staticExtras.startups(),
  predictionLog: () => staticExtras.predictionLog(),
  anomalies: () => staticExtras.anomalies(),
  prices: () => staticExtras.prices(),
  latestPrices: () => staticExtras.latestPrices(),
};

const EXTRAS_BY_SOURCE = { api: liveExtras, static: demoExtras, mocks: mockExtras } as const;

/** Forecasts, nowcasts, predictions, anomalies, prices, scenarios and Ask. */
export const extras: ExtrasApi = EXTRAS_BY_SOURCE[DATA_SOURCE];
