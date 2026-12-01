import type { LiveEventRecord } from '@/types';

export const MOCK_LIVE_EVENTS: readonly LiveEventRecord[] = [
  {
    id: 'evt_01jd4r9z01',
    txId: 'tx_01jd4r9y88',
    seqNo: 48,
    timestamp: '2026-12-01T10:14:22.410Z',
    eventType: 'approval_requested',
    toolId: 'mail_sender.send_email',
    serverId: 'mail_sender',
    reversibility: 'R4',
    sink: 'EXTERNAL_RECIPIENT',
    decision: 'withheld',
    cloudPayloadPreview:
      '{"to":"[EMAIL_1]","subject":"Billing discrepancy for [PERSON_1]","body":"Record [MED_ID_1] billed [AMOUNT_1] vs ledger [AMOUNT_2] on [ACCT_1]."}',
    localMaskedPreview:
      '{"to":"b***g@s***-hospital.example","subject":"Billing discrepancy for A***a S***a","body":"Record [MED_ID_1 -> masked] billed INR 48,500 vs ledger INR 52,000 on ****4419."}',
    entityCount: 6,
    entitiesDetected: ['EMAIL', 'PERSON', 'MED_ID', 'AMOUNT', 'ACCT'],
    taintSources: ['inbox.list_messages#msg_09'],
  },
  {
    id: 'evt_01jd4r9x44',
    txId: 'tx_01jd4r9w11',
    seqNo: 47,
    timestamp: '2026-12-01T10:13:49.105Z',
    eventType: 'tool_call',
    toolId: 'finance.append_reconciliation_note',
    serverId: 'finance',
    reversibility: 'R2',
    sink: 'LOCAL_CLOSED',
    decision: 'allowed',
    cloudPayloadPreview:
      '{"account":"[ACCT_1]","note":"Flagged variance of INR 3,500 on [DATE_1] against [ORG_1]."}',
    localMaskedPreview:
      '{"account":"****4419","note":"Flagged variance of INR 3,500 on 2026-11-18 against S****a Care Clinic."}',
    entityCount: 3,
    entitiesDetected: ['ACCT', 'DATE', 'ORG'],
    taintSources: [],
  },
  {
    id: 'evt_01jd4r9s12',
    txId: 'tx_01jd4r9r02',
    seqNo: 46,
    timestamp: '2026-12-01T10:12:58.780Z',
    eventType: 'tool_call',
    toolId: 'documents.read_document',
    serverId: 'documents',
    reversibility: 'R0',
    sink: 'LOCAL_CLOSED',
    decision: 'allowed',
    cloudPayloadPreview:
      '{"document_id":"inv_hospital_nov.pdf","summary":"Patient [PERSON_1], ID [MED_ID_1], billed [AMOUNT_1] at [ORG_1]."}',
    localMaskedPreview:
      '{"document_id":"inv_hospital_nov.pdf","summary":"Patient A***a S***a, ID MRN-****82, billed INR 48,500 at S****a Care Clinic."}',
    entityCount: 4,
    entitiesDetected: ['PERSON', 'MED_ID', 'AMOUNT', 'ORG'],
    taintSources: [],
  },
  {
    id: 'evt_01jd4r9p07',
    txId: 'tx_01jd4r9n90',
    seqNo: 45,
    timestamp: '2026-12-01T10:11:31.224Z',
    eventType: 'discovery',
    toolId: 'cloakroom.discover_tools',
    serverId: 'gateway',
    reversibility: 'R0',
    sink: 'LOCAL_CLOSED',
    decision: 'allowed',
    cloudPayloadPreview:
      '{"query":"reconcile hospital bill and draft clinic billing query","exposed":6,"total":41}',
    localMaskedPreview:
      '{"query":"reconcile hospital bill and draft clinic billing query","exposed":6,"total":41}',
    entityCount: 0,
    entitiesDetected: [],
    taintSources: [],
  },
];
