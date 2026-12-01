export const INSTALL_COMMAND = 'uv tool install .';
const WRAPPED_COMMAND = 'cloak';
const WRAPPED_ARGS = ['serve', '--stdio'] as const;
const TYPING_INTERVALS = [47, 60, 42, 49, 55, 36];

export interface HostExample {
  readonly name: string;
  readonly file: string;
  readonly server: string;
  readonly launcher: string;
  readonly arg: string;
  readonly tool: string;
  readonly description: string;
  readonly cli?: boolean;
}

export const HOSTS = [
  {
    name: 'Claude Desktop',
    file: 'claude_desktop_config.json',
    server: 'documents',
    launcher: 'python',
    arg: '/example/mcp/documents.py',
    tool: 'list_documents',
    description: 'List workspace documents.',
  },
  {
    name: 'Cursor',
    file: '.cursor/mcp.json',
    server: 'finance',
    launcher: 'python',
    arg: '/example/mcp/finance.py',
    tool: 'list_claims',
    description: 'List claims in the local ledger.',
  },
  {
    name: 'MCP CLI',
    file: '.mcp.json',
    server: 'inbox',
    launcher: 'python',
    arg: '/example/mcp/inbox.py',
    tool: 'list_messages',
    description: 'List messages from the local inbox.',
    cli: true,
  },
] as const satisfies readonly HostExample[];

export type ConfigField = 'server' | 'command' | 'args';
export type ConfigPhase = 'original' | 'editing' | 'wrapped';

interface TerminalLine {
  readonly at: number;
  readonly text: string;
  readonly kind: 'command' | 'output' | 'context' | 'decision';
  readonly prefix?: string;
}

export const BEATS = {
  init: 2540,
  review: 5290,
  wrap: 9510,
  wrapped: 11420,
  session: 12370,
  room: 13860,
  end: 14680,
} as const;

function launchArgs(host: HostExample) {
  return [host.arg];
}

export function buildConfig(host: HostExample, wrapped: boolean) {
  return {
    mcpServers: {
      [host.server]: {
        ...(host.cli ? { type: 'stdio' } : {}),
        command: wrapped ? WRAPPED_COMMAND : host.launcher,
        args: wrapped ? WRAPPED_ARGS : launchArgs(host),
      },
    },
  };
}

function getTranscript(host: HostExample): readonly TerminalLine[] {
  return [
    { at: 0, kind: 'command', text: INSTALL_COMMAND },
    { at: 1660, kind: 'output', text: 'Installed Cloakroom from this checkout.' },
    { at: BEATS.init, kind: 'command', text: 'cloak init' },
    {
      at: 3470,
      kind: 'output',
      text: host.cli ? 'Example import: ' + host.file : 'Found ' + host.file,
    },
    { at: 4140, kind: 'output', text: 'Discovered ' + host.server + ' over stdio.' },
    {
      at: 4810,
      kind: 'output',
      text: 'Binding: ' + host.server + '.' + host.tool + ' / R0, local closed',
    },
    { at: BEATS.review, kind: 'output', text: 'Review ' + host.tool + ': ' + host.description },
    {
      at: 5890,
      kind: 'context',
      text: 'inputSchema: {"type":"object","properties":{},"additionalProperties":false}',
    },
    { at: 7410, kind: 'decision', prefix: 'Accept initial pin? [y/N]', text: 'y' },
    { at: 8070, kind: 'output', text: 'Accepted by operator. Wrote mcp.lock.json.' },
    { at: 8830, kind: 'output', text: 'Backed up ' + host.file + '.' },
    {
      at: BEATS.wrap,
      kind: 'output',
      text: 'Wrapping ' + host.server + ' with cloak serve --stdio.',
    },
    {
      at: BEATS.wrapped,
      kind: 'output',
      text: 'Preserved downstream launch: ' + host.launcher + ' ' + host.arg,
    },
    {
      at: BEATS.session,
      kind: 'output',
      text: 'Host connected to local cloakd in an isolated session.',
    },
    {
      at: BEATS.room,
      kind: 'output',
      text: 'Operator opened the loopback Control Room after local bootstrap.',
    },
  ];
}

function typedText(text: string, elapsed: number, initialDelay: number) {
  let next = initialDelay;
  let length = 0;
  while (length < text.length && elapsed >= next) {
    next += TYPING_INTERVALS[length % TYPING_INTERVALS.length] ?? 48;
    length += 1;
  }
  return text.slice(0, length);
}

export function transcriptAt(host: HostExample, elapsed: number) {
  return getTranscript(host)
    .filter((line) => line.at <= elapsed)
    .map((line) => ({
      ...line,
      visible:
        line.kind === 'command'
          ? typedText(line.text, elapsed - line.at, 360)
          : line.kind === 'decision'
            ? typedText(line.text, elapsed - line.at, 430)
            : line.text,
    }));
}

function editValue(original: string, replacement: string, elapsed: number) {
  const removeMs = original.length * 22;
  if (elapsed < removeMs) {
    return original.slice(0, original.length - Math.floor(elapsed / 22));
  }
  return replacement.slice(0, Math.max(0, Math.floor((elapsed - removeMs - 65) / 53)));
}

export function configurationAt(host: HostExample, elapsed: number) {
  if (elapsed < BEATS.wrap) {
    return { phase: 'original' as const, command: host.launcher, args: launchArgs(host) };
  }

  if (elapsed >= BEATS.wrapped) {
    return { phase: 'wrapped' as const, command: WRAPPED_COMMAND, args: WRAPPED_ARGS };
  }

  const sinceWrap = elapsed - BEATS.wrap;
  const [arg1 = '', arg2 = ''] = launchArgs(host);
  return {
    phase: 'editing' as const,
    command: editValue(host.launcher, WRAPPED_COMMAND, sinceWrap),
    args: [
      editValue(arg1, WRAPPED_ARGS[0], Math.max(0, sinceWrap - 510)),
      editValue(arg2, WRAPPED_ARGS[1], Math.max(0, sinceWrap - 880)),
    ],
  };
}

export function stageAt(elapsed: number) {
  if (elapsed >= BEATS.room) return 'Control Room';
  if (elapsed >= BEATS.session) return 'Host session';
  if (elapsed >= BEATS.wrap) return 'Wrap configuration';
  if (elapsed >= BEATS.review) return 'Review initial pin';
  if (elapsed >= BEATS.init) return 'Discover host configuration';
  return 'Install from checkout';
}
