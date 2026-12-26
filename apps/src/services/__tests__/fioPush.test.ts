import { fioPushImage } from '../fioPush';

it('accepts only a known face on system alerts', () => {
  const alert = { notification_type: 'SYSTEM', fio_face: 'review' };
  expect(fioPushImage(alert)).toBe('https://confio.lat/graphql/fio/v1/push/review.png');
  expect(fioPushImage({ ...alert, fio_face: '../unknown' })).toBeUndefined();
  expect(fioPushImage({ ...alert, notification_type: 'SECURITY' })).toBeUndefined();
  expect(fioPushImage()).toBeUndefined();
});
