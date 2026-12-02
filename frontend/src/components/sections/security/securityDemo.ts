export interface DemoField {
  readonly name: string;
  readonly value: string;
  readonly handle?: string;
}

export const SOURCE_TOOL = 'inbox.read_message';

export const DEMO_FIELDS: readonly DemoField[] = [
  { name: 'patient', value: 'Mira Sen', handle: '[PERSON_1]' },
  { name: 'email', value: 'mira@lakeview.example', handle: '[EMAIL_1]' },
  { name: 'account', value: '4401928371', handle: '[ACCT_1]' },
  { name: 'amount', value: '48500' },
  { name: 'line_items', value: '6' },
];
