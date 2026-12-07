import { Ajv2020 } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import type { WorkbenchPage, WorkbenchPageQuery, WorkspaceView } from '../../shared/workbench.js';
import { BackendContractError, checkContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { workbenchSchema } from './workbenchContracts.generated.js';

const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
  coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
addFormats.default(ajv);
for (const schema of frozenSchemas) ajv.addSchema(schema);
ajv.addSchema(workbenchSchema);
const queryCheck = ajv.compile({ $ref: `${workbenchSchema.$id}#/$defs/ListWorkspacesQuery` });
const pageCheck = ajv.compile({ $ref: `${workbenchSchema.$id}#/$defs/WorkspacePage` });

function invalid(): never { throw new BackendContractError('WORKBENCH_INVALID'); }

export function validateWorkbenchQuery(value: unknown): asserts value is WorkbenchPageQuery {
  checkContractJson(value);
  if (!queryCheck(value)) invalid();
}

export function validateWorkspacePage(value: unknown): asserts value is WorkbenchPage<WorkspaceView> {
  checkContractJson(value);
  if (!pageCheck(value)) invalid();
  const page = value as WorkbenchPage<WorkspaceView>;
  if (new Set(page.items.map((workspace) => workspace.id)).size !== page.items.length) invalid();
}
