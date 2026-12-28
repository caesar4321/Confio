from datetime import timedelta
from unittest.mock import Mock, patch

from graphene import ResolveInfo

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from users.models import Account, User

from .models import (
    Channel,
    ChannelKind,
    ContentItem,
    ContentStatus,
    ContentSurface,
    ContentSurfaceType,
    SupportConversation,
    SupportConversationStatus,
    SupportMessage,
    SupportSenderType,
)
from .push_service import ContentPushInProgress, send_content_item_push
from .schema import PortalDeleteContentItem, PortalSaveContentItem, Query


class MockInfo:
    class Context:
        def __init__(self, user):
            self.user = user

    def __init__(self, user):
        self.context = self.Context(user)


class PortalSupportConversationSearchTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username='staff',
            email='staff@example.com',
            password='testpass123',
            firebase_uid='firebase-staff',
            is_staff=True,
        )
        self.staff.is_verified = lambda: True
        self.query = Query()
        # graphql_jwt finds the GraphQL info argument by type before checking the staff user.
        self.info = Mock(spec=ResolveInfo, context=MockInfo.Context(self.staff))

    def _create_conversation(self, index, *, first_name='User', last_name='', email=None, body='General question', minutes_ago=0):
        user = User.objects.create_user(
            username=f'user{index}',
            email=email or f'user{index}@example.com',
            password='testpass123',
            firebase_uid=f'firebase-user-{index}',
            first_name=first_name,
            last_name=last_name,
        )
        account = Account.objects.create(user=user, account_type='personal', account_index=0)
        conversation = SupportConversation.objects.create(
            user=user,
            account=account,
            status=SupportConversationStatus.OPEN,
            last_message_at=timezone.now() - timedelta(minutes=minutes_ago),
        )
        SupportMessage.objects.create(
            conversation=conversation,
            sender_type=SupportSenderType.USER,
            sender_user=user,
            body=body,
            created_at=conversation.last_message_at,
        )
        return conversation

    def test_search_matches_customer_outside_default_first_100(self):
        target = self._create_conversation(
            999,
            first_name='Needle',
            last_name='Customer',
            minutes_ago=999,
        )
        for index in range(105):
            self._create_conversation(index, minutes_ago=index)

        results = self.query.resolve_portal_support_conversations(
            self.info,
            status=SupportConversationStatus.OPEN,
            search='Needle',
        )

        self.assertEqual([result.id for result in results], [str(target.id)])

    def test_search_matches_message_body_outside_default_first_100(self):
        target = self._create_conversation(
            1000,
            body='My transfer has the unique reference AlphaNeedle42',
            minutes_ago=999,
        )
        for index in range(105):
            self._create_conversation(index, minutes_ago=index)

        results = self.query.resolve_portal_support_conversations(
            self.info,
            status=SupportConversationStatus.OPEN,
            search='AlphaNeedle42',
        )

        self.assertEqual([result.id for result in results], [str(target.id)])


class PortalContentMutationTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username='content-staff',
            email='content-staff@example.com',
            password='testpass123',
            firebase_uid='firebase-content-staff',
            is_staff=True,
        )
        self.staff.is_verified = lambda: True
        self.info = MockInfo(self.staff)
        self.channel = Channel.objects.create(
            slug='test-confio-news',
            kind=ChannelKind.NEWS,
            title='Confío News',
        )

    def test_staff_can_delete_portal_content_item(self):
        item = ContentItem.objects.create(
            channel=self.channel,
            author_user=self.staff,
            owner_type='SYSTEM',
            item_type='NEWS',
            status=ContentStatus.DRAFT,
            title='Draft to remove',
            body='Body copy',
        )
        ContentSurface.objects.create(
            content_item=item,
            surface=ContentSurfaceType.CHANNEL,
            rank=1,
        )

        result = PortalDeleteContentItem.mutate.__wrapped__(
            PortalDeleteContentItem,
            None,
            self.info,
            content_item_id=item.id,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.deleted_content_item_id, str(item.id))
        self.assertFalse(ContentItem.objects.filter(id=item.id).exists())
        self.assertFalse(ContentSurface.objects.filter(content_item_id=item.id).exists())

    @patch('inbox.tasks.send_content_item_push_task.delay')
    def test_publishing_from_portal_enqueues_exactly_one_push(self, enqueue_push):
        with self.captureOnCommitCallbacks(execute=True):
            result = PortalSaveContentItem.mutate.__wrapped__(
                PortalSaveContentItem,
                None,
                self.info,
                channel_slug=self.channel.slug,
                item_type='NEWS',
                status=ContentStatus.PUBLISHED,
                title='One publication',
                body='One delivery',
                send_push=True,
                send_in_app=True,
                surfaces=[ContentSurfaceType.CHANNEL],
            )

        self.assertTrue(result.success)
        enqueue_push.assert_called_once_with(int(result.content_item.id))


class ContentPushDeliveryClaimTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(
            username='push-author',
            email='push-author@example.com',
            password='testpass123',
            firebase_uid='firebase-push-author',
            is_staff=True,
        )
        self.channel = Channel.objects.create(
            slug='push-news',
            kind=ChannelKind.NEWS,
            title='Push News',
        )
        self.item = ContentItem.objects.create(
            channel=self.channel,
            author_user=self.author,
            owner_type='SYSTEM',
            item_type='NEWS',
            status=ContentStatus.PUBLISHED,
            title='Push claim test',
            body='Body',
            published_at=timezone.now(),
            send_push=True,
        )

    @patch('inbox.push_service._send_channel_push')
    def test_active_claim_blocks_a_duplicate_worker(self, send_channel_push):
        self.item.push_claimed_at = timezone.now()
        self.item.save(update_fields=['push_claimed_at', 'updated_at'])

        with self.assertRaises(ContentPushInProgress):
            send_content_item_push(self.item.id)

        send_channel_push.assert_not_called()

    @patch('inbox.push_service._send_channel_push')
    def test_stale_claim_is_recovered_and_finalized(self, send_channel_push):
        send_channel_push.return_value = {'sent': 3, 'failed': 0}
        self.item.push_claimed_at = timezone.now() - timedelta(minutes=11)
        self.item.save(update_fields=['push_claimed_at', 'updated_at'])

        result = send_content_item_push(self.item.id)

        self.assertEqual(result, {'sent': 3, 'failed': 0})
        self.item.refresh_from_db()
        self.assertIsNone(self.item.push_claimed_at)
        self.assertIsNotNone(self.item.push_sent_at)

    @patch('inbox.push_service._send_channel_push')
    def test_failed_delivery_releases_claim_for_retry(self, send_channel_push):
        send_channel_push.side_effect = RuntimeError('FCM unavailable')

        with self.assertRaisesRegex(RuntimeError, 'FCM unavailable'):
            send_content_item_push(self.item.id)

        self.item.refresh_from_db()
        self.assertIsNone(self.item.push_claimed_at)
        self.assertIsNone(self.item.push_sent_at)


class DiscoverStructuredDataTests(TestCase):
    def setUp(self):
        # TestCase owns the connection for the entire transaction, including client requests.
        stale_check = patch('config.middleware.close_old_connections')
        stale_check.start()
        self.addCleanup(stale_check.stop)
        self.founder_user = User.objects.create_user(
            username='julianmoon',
            password='testpass123',
            firebase_uid='firebase-julian',
            first_name='Julian',
            last_name='Moon',
        )
        self.founder_channel = Channel.objects.create(
            slug='founder',
            kind=ChannelKind.FOUNDER,
            title='Founder',
        )
        self.news_channel = Channel.objects.create(
            slug='news',
            kind=ChannelKind.NEWS,
            title='News',
        )

    def _publish(self, *, channel, title, author_user=None, metadata=None):
        item = ContentItem.objects.create(
            channel=channel,
            author_user=author_user,
            owner_type='SYSTEM',
            item_type='NEWS',
            status=ContentStatus.PUBLISHED,
            title=title,
            body='Body copy for structured data test.',
            published_at=timezone.now(),
            metadata=metadata or {},
        )
        ContentSurface.objects.create(
            content_item=item,
            surface=ContentSurfaceType.DISCOVER,
            rank=1,
        )
        return item

    def test_founder_posts_render_person_author_schema(self):
        item = self._publish(
            channel=self.founder_channel,
            title='Founder update',
            author_user=self.founder_user,
        )

        response = self.client.get(
            reverse('discover_post_detail', kwargs={'post_id': item.id, 'slug': 'founder-update'})
        )

        self.assertContains(response, '"@type": "Person"')
        self.assertContains(response, '"name": "Julian Moon"')
        self.assertContains(response, '"jobTitle": "Founder"')
        self.assertContains(response, '"worksFor": {')
    def test_news_posts_can_render_organization_author_schema_from_metadata(self):
        item = self._publish(
            channel=self.news_channel,
            title='Market note',
            metadata={
                'schema_author_type': 'organization',
                'schema_author_name': 'Confío News',
                'schema_author_url': 'https://confio.lat/discover/',
            },
        )

        response = self.client.get(
            reverse('discover_post_detail', kwargs={'post_id': item.id, 'slug': 'market-note'})
        )

        self.assertContains(response, '"@type": "Organization"')
        self.assertContains(response, '"name": "Confío News"')
        self.assertNotContains(response, '"jobTitle": "Founder"')
