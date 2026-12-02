export const GITHUB_REPO_URL = 'https://github.com/nikhilvirdi/Cloakroom';
export const DOCS_URL = 'https://github.com/nikhilvirdi/Cloakroom#documentation';
export const CONTROL_ROOM_PATH = '/activity';
export const APPROVALS_PATH = '/approvals';
export const SECURITY_PATH = '/security';
export const OBSERVABILITY_PATH = '/observability';

export const NAV_SECTIONS = [
  { label: 'Product', href: '/#product' },
  { label: 'How it works', href: '/#how-it-works' },
  { label: 'Security model', href: '/#security' },
] as const;

export const CONTROL_ROOM_LINKS = [
  { label: 'Activity', to: CONTROL_ROOM_PATH },
  { label: 'Approvals', to: APPROVALS_PATH },
  { label: 'Security', to: SECURITY_PATH },
  { label: 'Observability', to: OBSERVABILITY_PATH },
] as const;
