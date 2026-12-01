export const GITHUB_REPO_URL = 'https://github.com/nikhilvirdi/Cloakroom';
export const DOCS_URL = 'https://github.com/nikhilvirdi/Cloakroom#documentation';
export const CONTROL_ROOM_PATH = '/activity';

export interface ReservedSectionLink {
  readonly label: string;
}

export const RESERVED_NAV_SECTIONS: readonly ReservedSectionLink[] = [
  { label: 'Product' },
  { label: 'How it works' },
  { label: 'Security' },
] as const;
