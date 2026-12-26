import {AnalyticsService} from './analyticsService';

type Action =
  | 'visit'
  | 'ideas'
  | 'stories'
  | 'stats'
  | 'story_open'
  | 'compose'
  | 'submitted'
  | `${'try' | 'done'}_${'reply' | 'split' | 'trip'}`;

export function communityEvent(action: Action) {
  void AnalyticsService.logFunnelEvent('fio_community', {action}).catch(() => undefined);
}
