const { io } = require('socket.io-client');
const fs = require('fs');

const base = process.env.BASE || 'http://127.0.0.1:8000';
const tokenPath = process.env.TOKEN_PATH || 'C:/Users/d38ku/Desktop/IRIS Vision/socket_token.txt';
let token = null;
try {
  token = fs.readFileSync(tokenPath, 'utf8').trim();
} catch (e) {
  console.error('Failed to read token file', e.message);
  process.exit(1);
}

console.log('Using base', base);

const socket = io(base, {
  auth: { token },
  transports: ['polling'],
  upgrade: false,
  reconnection: false,
});

socket.on('connect', () => {
  console.log('connected, id=', socket.id, 'transport=', socket.io && socket.io.transport && socket.io.transport.name);
});

socket.on('connect_error', (err) => {
  console.error('connect_error', err && err.message);
  socket.close();
  process.exit(2);
});

socket.on('disconnect', (reason) => {
  console.log('disconnected', reason);
});

socket.on('camera_fps', d => {
  console.log('camera_fps', JSON.stringify(d));
});

socket.on('camera_frame', payload => {
  if (!payload) return;
  console.log('camera_frame', payload.camera_id, 'timestamp', payload.timestamp);
});

// run for 20s then exit
setTimeout(() => {
  console.log('timeout, closing');
  socket.close();
  process.exit(0);
}, 20000);
