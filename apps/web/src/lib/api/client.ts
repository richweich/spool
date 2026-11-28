import createClient from "openapi-fetch";

import type { paths } from "./schema";

// Typed client for store-api. Paths, parameters, request bodies and responses all come from
// schema.d.ts, which is generated from store-api's OpenAPI schema (`make api-client`).
// baseUrl "" means same-origin: the browser calls /api/* here and src/proxy.ts forwards it.
export const api = createClient<paths>({ baseUrl: "" });
