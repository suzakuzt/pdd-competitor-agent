import {Client} from '../runtime/chrome-devtools-mcp/node_modules/chrome-devtools-mcp/build/src/third_party/index.js';
import {configureDaemonTimeout} from './chrome_daemon_timeout.mjs';
configureDaemonTimeout(Client);
