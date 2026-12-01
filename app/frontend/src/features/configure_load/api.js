// Configure Load endpoints.
import { call, qs } from '../../core/api.js'

export const configureLoadApi = {
  sourceCdf: (table) => call('GET', `/api/source-cdf?${qs({ table })}`),
  loadConfig: (uid) => call('GET', `/api/tables/${uid}/load-config`),
  // the pickers, the columns and the change data feed of the chosen source, in one request
  loadSource: (uid, catalog, schema, table) => call('GET', `/api/tables/${uid}/load-source?${qs({ catalog, schema, table })}`),
  saveLoadConfig: (uid, body) => call('PUT', `/api/tables/${uid}/load-config`, body),
  loadPreview: (uid, body) => call('POST', `/api/tables/${uid}/preview`, body),
  sourceCatalog: (catalog, schema) => call('GET', `/api/source-catalog?${qs({ catalog, schema })}`),
}
