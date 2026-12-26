const faces = new Set(['happy', 'listening', 'working', 'review', 'concerned', 'thinking', 'idle']);

export function fioPushImage(data?: Record<string, unknown>): string | undefined {
  const face = data?.fio_face;
  if (data?.notification_type !== 'SYSTEM' || typeof face !== 'string' || !faces.has(face)) return;
  return 'https://confio.lat/graphql/fio/v1/push/' + face + '.png';
}
