// Add Child endpoints.
import { call, qs } from '../../core/api.js'

export const addChildApi = {
  addChild: (uid, name, types, values, userDefined) => call('POST', `/api/nodes/${uid}/children`, { name, types, values, user_defined: userDefined }),
  createNodeType: (body) => call('POST', '/api/nodetypes', body),
  // Import table: the catalog / schema / table pickers, then the chosen table's columns and types
  sourceCatalog: (catalog, schema) => call('GET', `/api/source-catalog?${qs({ catalog, schema })}`),
  tableColumns: (table) => call('GET', `/api/nodetypes/table-columns?${qs({ table })}`),
}
