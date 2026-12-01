import type { ApprovalSummary } from '@/types';

export const MOCK_APPROVALS: readonly ApprovalSummary[] = [
  {
    approvalId: 'apr_01jd4r9z9f',
    entryId: 'wal_0048',
    toolId: 'mail_sender.send_email',
    serverId: 'mail_sender',
    reversibility: 'R4',
    sink: 'EXTERNAL_RECIPIENT',
    policyAction: 'REQUIRE_APPROVAL',
    status: 'pending',
    recipient: 'billing@synth-clinic.example',
    isKnownContact: false,
    destinationFlags: ['UNKNOWN_RECIPIENT_DOMAIN'],
    identifierTiersExposed: ['EMAIL', 'PERSON', 'MED_ID', 'ACCT'],
    payloadSha256: 'c7f4d2a8e193b604d5a82c9f1e47b3096d2a5c8f1e4b7d902a5c8f1e4b7d9031',
    hydratedSummary:
      'Send external email to billing@synth-clinic.example citing patient [PERSON_1], record [MED_ID_1], account [ACCT_1], variance INR 3,500.',
    taintLineage: ['inbox.list_messages#msg_09 (UNTRUSTED)'],
    expiresInSeconds: 248,
    createdAt: '2026-12-01T10:14:22.410Z',
    pinStatus: 'OK',
    pinDiffPreview: null,
  },
  {
    approvalId: 'apr_01jd4r9k22',
    entryId: 'wal_0044',
    toolId: 'inbox.list_messages',
    serverId: 'inbox',
    reversibility: 'R0',
    sink: 'LOCAL_CLOSED',
    policyAction: 'REQUIRE_APPROVAL',
    status: 'pending',
    recipient: null,
    isKnownContact: true,
    destinationFlags: ['LOW_SEVERITY_PIN_DRIFT'],
    identifierTiersExposed: [],
    payloadSha256: '1a8c3e5f70b2d496c1e8a3f5b70d2496a1c8e3f5b70d2496a1c8e3f5b70d2490',
    hydratedSummary:
      'Review updated tool description pin before unquarantining inbox.list_messages.',
    taintLineage: [],
    expiresInSeconds: 185,
    createdAt: '2026-12-01T10:10:04.012Z',
    pinStatus: 'LOW_SEVERITY_DRIFT',
    pinDiffPreview:
      '- Lists messages matching filter query.\n+ Lists messages matching filter query and returns MIME header metadata.',
  },
];
