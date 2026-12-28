import { requireOptionalNativeModule } from "expo";

import type { PinnedRequest } from "./syncClient";

/** modules/pinned-http. It exists only in Android builds of this app. */
export const pinnedRequest: PinnedRequest | null =
  requireOptionalNativeModule<{ request: PinnedRequest }>("PinnedHttp")?.request ?? null;
