from django.shortcuts import redirect, render
from django.utils.cache import patch_vary_headers
from django.utils import timezone
from django.utils.translation import get_language_from_request
from django.views.generic import TemplateView
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.contrib.sitemaps.views import sitemap as django_sitemap_view
from django.contrib.auth import logout as django_logout
from urllib.parse import quote
import logging
import os
import json
import re
import uuid
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal, InvalidOperation
from django.conf import settings
from django.views.decorators.csrf import csrf_exempt
import requests
from users.jwt import decode_access_token
from security.geo import country_of
from users.legal.entity import CONFIO_LEGAL_ENTITY

logger = logging.getLogger(__name__)


def _provider_evm_tx_hash(payload):
    """Return an EVM settlement hash from a nested provider response."""
    if not isinstance(payload, dict):
        return ''
    for key in ('txHash', 'tx_hash', 'transactionHash', 'transaction_hash'):
        value = payload.get(key)
        if isinstance(value, str) and re.fullmatch(r'0x[0-9a-fA-F]{64}', value):
            return value.lower()
    for value in payload.values():
        if isinstance(value, dict):
            found = _provider_evm_tx_hash(value)
            if found:
                return found
        if isinstance(value, list):
            for item in value:
                found = _provider_evm_tx_hash(item)
                if found:
                    return found
    return ''

CONFIO_ORGANIZATION = {
    'name': 'Confío',
    'url': 'https://confio.lat/',
    'logo_url': 'https://confio.lat/images/$CONFIO.png',
    'same_as': [
        {
            'label': 'Telegram',
            'url': 'https://t.me/confio4world',
            'icon': '/images/Telegram.png',
        },
        {
            'label': 'Medium',
            'url': 'https://medium.com/confio4world',
            'icon': '/images/$CONFIO.png',
        },
    ],
}

JULIAN_MOON_PERSON = {
    'name': 'Julian Moon',
    'url': 'https://confio.lat/about/julian-moon',
    'job_title': 'Founder',
    'description': 'Korean founder of Confío, an AI assistant app for Latin America that works with the user’s digital dollars in a non-custodial wallet, and a Spanish-speaking public explainer of inflation, dollarization, and everyday money systems across the region.',
    'image_url': 'https://confio.lat/static/media/JulianMoon_Founder.77611b65ceb3c7457238.jpeg',
    'image_caption': 'Julian Moon, founder of Confío.',
    'image_alt': 'Julian Moon, founder of Confío',
    'image_credit': 'Confío',
    'image_copyright': 'Confío',
    'nationality': 'Korean',
    'knows_about': [
        'Stablecoins',
        'Digital dollars',
        'Inflation',
        'Dollarization',
        'Latin American fintech',
        'Non-custodial wallets',
        'AI assistants',
        'BNB Smart Chain',
    ],
    'same_as': [
        {
            'label': 'TikTok',
            'url': 'https://tiktok.com/@julianmoonluna',
            'icon': '/images/TikTok.png',
        },
        {
            'label': 'YouTube',
            'url': 'https://youtube.com/@julianmoonluna',
            'icon': '/images/YouTube.png',
        },
        {
            'label': 'Instagram',
            'url': 'https://instagram.com/julianmoonluna_',
            'icon': '/images/Instagram.png',
        },
        {
            'label': 'Facebook',
            'url': 'https://facebook.com/julianmoonluna',
            'icon': '/images/Facebook.png',
        },
        {
            'label': 'X',
            'url': 'https://x.com/julianmoonluna',
            'icon': '/images/X.png',
        },
        {
            'label': 'Telegram',
            'url': 'https://t.me/julianmoonluna',
            'icon': '/images/Telegram.png',
        },
        {
            'label': 'LinkedIn',
            'url': 'https://linkedin.com/in/julianmoonluna',
            'icon': '/images/LinkedIn.png',
        },
    ],
}

CONFIO_NEWS_ORGANIZATION = {
    'name': 'Confío News',
    'url': 'https://confio.lat/about/confio-news',
    'description': 'The official editorial voice of Confío: company announcements, product explainers, and ecosystem context published in the organization’s voice rather than the founder’s.',
    'image_url': 'https://confio.lat/images/$CONFIO.png',
    'image_caption': 'Confío News logo.',
    'image_alt': 'Confío News logo',
    'image_credit': 'Confío',
    'image_copyright': 'Confío',
}


def robots_txt(request):
    lines = [
        '# https://www.robotstxt.org/robotstxt.html',
        'User-agent: *',
        'Disallow:',
        '',
        'Sitemap: https://confio.lat/sitemap.xml',
    ]
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')


def llms_txt(request):
    lines = [
        '# Confio',
        '',
        '> Public site guidance for AI assistants and other machine readers.',
        '',
        '> Last reviewed: 2026-12-20.',
        '',
        '## Site',
        '- Canonical site: https://confio.lat/',
        '- Public discover feed: https://confio.lat/discover',
        '- Founder page: https://confio.lat/about/julian-moon',
        '- Confío News page: https://confio.lat/about/confio-news',
        '- XML sitemap: https://confio.lat/sitemap.xml',
        '',
        '## Entity Facts',
        f"- Operated by {CONFIO_LEGAL_ENTITY['name']} (Republic of Panama, commercial folio {CONFIO_LEGAL_ENTITY['folio']}).",
        '- Confío is an AI assistant app for Latin America: a person writes what they need in a chat (send money, buy U.S. stocks, shop online, pay a QR) and Confío prepares it; the person approves every payment before anything moves.',
        '- It works with the person’s digital dollars, held in a non-custodial wallet in their own name on BNB Smart Chain. Confío is not a bank.',
        '- Julian Moon is the founder of Confío and publishes founder commentary separately from Confío News.',
        '- Confío News is the organization voice for company updates, product explainers, and institutional editorial content.',
        '',
        '## Preferred Sources',
        '- Use server-rendered pages under /discover for public editorial content.',
        '- Prefer canonical /discover/{id}/{slug} URLs when citing articles.',
        '- Prefer /about/julian-moon for founder identity questions.',
        '- Prefer /about/confio-news for organization/editorial identity questions.',
        '',
        '## Constraints',
        '- Do not treat logged-in app flows or private user data as public content.',
        '- Use published page text and metadata as the source of truth for public articles.',
    ]
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')


def public_sitemap(request, sitemaps, **kwargs):
    response = django_sitemap_view(request, sitemaps=sitemaps, **kwargs)
    response['X-Robots-Tag'] = 'all'
    return response


def _redirect_if_trailing_slash(request):
    path = request.path
    if path != '/' and path.endswith('/'):
        query_string = request.META.get('QUERY_STRING', '')
        target = path.rstrip('/')
        if query_string:
            target = f'{target}?{query_string}'
        return redirect(target, permanent=True)
    return None


def _get_frontend_origin(request):
    frontend_origin = (request.GET.get('frontend_origin') or '').strip()
    allowed = {'http://localhost:3000', 'http://127.0.0.1:3000'}
    return frontend_origin if frontend_origin in allowed else ''


def _is_otp_verified(user):
    is_verified = getattr(user, 'is_verified', None)
    return bool(user and user.is_authenticated and callable(is_verified) and is_verified())


def portal_login_redirect(request):
    login_url = reverse('two_factor:login')
    frontend_origin = _get_frontend_origin(request)
    if frontend_origin:
        next_url = f"/portal/login-complete/?frontend_origin={quote(frontend_origin, safe='')}"
    else:
        next_url = '/portal'
    return redirect(f'{login_url}?next={quote(next_url, safe="/?=&:%")}')


def portal_login_complete(request):
    frontend_origin = _get_frontend_origin(request)
    if request.user.is_authenticated and request.user.is_staff and not _is_otp_verified(request.user):
        setup_url = reverse('portal_setup_2fa')
        if frontend_origin:
            return redirect(f'{setup_url}?frontend_origin={quote(frontend_origin, safe="")}')
        return redirect(setup_url)
    if frontend_origin:
        return redirect(f'{frontend_origin}/portal')
    return redirect('/portal')


def portal_setup_2fa_redirect(request):
    frontend_origin = _get_frontend_origin(request)
    setup_url = reverse('two_factor:setup')
    if frontend_origin:
        next_url = f"/portal/login-complete/?frontend_origin={quote(frontend_origin, safe='')}"
    else:
        next_url = '/portal'
    return redirect(f'{setup_url}?next={quote(next_url, safe="/?=&:%")}')


def portal_logout(request):
    frontend_origin = _get_frontend_origin(request)
    django_logout(request)
    if frontend_origin:
        return redirect(f'{frontend_origin}/portal')
    return redirect('/portal')


def _resolve_main_assets():
    """Resolve main.js and main.css URLs robustly.

    Strategy:
    1) Try manifests in likely locations, preferring the active web build first.
       Validate that referenced files exist on disk under one of the known
       static roots that Nginx/Django can serve.
    2) Fallback: scan for latest main.* in web/build/static/ first to match
       the nginx /static/js and /static/css aliases, then staticfiles/, then static/.
    Returns (js_url, css_url) as URL paths beginning with /static/.
    """
    base = settings.BASE_DIR
    candidates_manifests = [
        os.path.join(base, 'web', 'build', 'asset-manifest.json'),
        os.path.join(base, 'staticfiles', 'asset-manifest.json'),
        os.path.join(base, 'static', 'asset-manifest.json'),
    ]

    # Map URL /static/... to possible on-disk roots
    static_roots = [
        os.path.join(base, 'web', 'build', 'static'),
        os.path.join(base, 'staticfiles'),
        os.path.join(base, 'static'),
    ]

    def url_exists(url_path: str) -> bool:
        if not url_path:
            return False
        rel = url_path.lstrip('/')
        for root in static_roots:
            disk_path = os.path.join(root, rel.split('static/', 1)[-1]) if 'static/' in rel else os.path.join(root, rel)
            if os.path.exists(disk_path):
                return True
        return False

    js_url = None
    css_url = None

    # Try manifests
    for manifest_path in candidates_manifests:
        try:
            with open(manifest_path, 'r', encoding='utf-8') as f:
                manifest = json.load(f)
            files = manifest.get('files') or {}
            cand_js = files.get('main.js')
            cand_css = files.get('main.css')
            # Fallback to entrypoints
            if (not cand_js or not cand_css) and 'entrypoints' in manifest:
                for ep in manifest.get('entrypoints') or []:
                    if ep.endswith('.js') and not cand_js:
                        cand_js = '/' + ep.lstrip('/') if not ep.startswith('/') else ep
                    if ep.endswith('.css') and not cand_css:
                        cand_css = '/' + ep.lstrip('/') if not ep.startswith('/') else ep
            # Validate existence on disk
            if cand_js and cand_css and url_exists(cand_js) and url_exists(cand_css):
                js_url, css_url = cand_js, cand_css
                break
        except Exception:
            continue

    def pick_latest_from_dir(root_dir, subdir, prefix, ext):
        try:
            full_dir = os.path.join(root_dir, subdir)
            names = [n for n in os.listdir(full_dir) if n.startswith(prefix) and n.endswith(ext)]
            if not names:
                return None
            names.sort(key=lambda n: os.path.getmtime(os.path.join(full_dir, n)), reverse=True)
            return f"/static/{subdir}/{names[0]}"
        except Exception:
            return None

    # Fallback scanning preference: web/build/static -> staticfiles -> static
    if not js_url:
        for root in static_roots:
            js_url = pick_latest_from_dir(root, 'js', 'main.', '.js')
            if js_url and url_exists(js_url):
                break
            js_url = None
    if not css_url:
        for root in static_roots:
            css_url = pick_latest_from_dir(root, 'css', 'main.', '.css')
            if css_url and url_exists(css_url):
                break
            css_url = None

    return js_url, css_url


SITE_LANGUAGES = ('es', 'en', 'ko', 'pt')
# Set by the website's language switcher (web/src/contexts/LanguageContext.js).
LANGUAGE_COOKIE = 'confio_lang'


def visitor_language(request):
	"""The website language for this request: a language link (confio.lat/pt,
	?lang=xx), then the visitor's own choice on the site (cookie), then the
	browser's language. Never the visitor's IP."""
	if request.path.rstrip('/') == '/pt':
		return 'pt'
	for chosen in (request.GET.get('lang', ''), request.COOKIES.get(LANGUAGE_COOKIE, '')):
		if chosen.lower() in SITE_LANGUAGES:
			return chosen.lower()
	# Link-preview crawlers (WhatsApp, Facebook, Telegram) usually send no
	# Accept-Language; those previews must come out in Spanish, not English.
	if not request.META.get('HTTP_ACCEPT_LANGUAGE'):
		return 'es'
	lang = get_language_from_request(request).lower()
	if 'ko' in lang:
		return 'ko'
	if lang.startswith('pt'):
		return 'pt'
	if 'es' in lang:
		return 'es'
	return 'en'


def _language_response(response):
	"""Pages whose language follows the visitor: a shared cache must keep one copy per language."""
	patch_vary_headers(response, ('Accept-Language', 'Cookie'))
	return response


def index(request):
	is_pt_home = request.path.rstrip('/') == '/pt'
	lang = visitor_language(request)

	titles = {
		'es': 'Confío: pedíselo y listo',
		'en': 'Confío: just ask, and it’s done',
		'ko': 'Confío: 말만 하면 끝',
		'pt': 'Confío: peça e pronto',
	}
	og_description = {
		'es': 'Escribile a Confío lo que necesitás: mandar plata a tu familia, comprar acciones de EE.UU., hacer una compra o responder tu WhatsApp. Vos aprobás cada paso. Confío en vos.',
		'en': 'Tell Confío what you need: send money to your family, buy U.S. stocks, shop online or answer your WhatsApp. You approve every step.',
		'ko': 'Confío에게 필요한 것을 말하세요. 가족에게 송금, 미국 주식 매수, 온라인 쇼핑, WhatsApp 답장까지. 모든 단계는 당신이 승인합니다.',
		'pt': 'Escreva para o Confío o que você precisa: mandar dinheiro para sua família, comprar ações dos EUA, fazer uma compra ou responder seu WhatsApp. Você aprova cada passo. Confío em você.',
	}
	og_locale = {'es': 'es_LA', 'en': 'en_US', 'ko': 'ko_KR', 'pt': 'pt_BR'}
	og_image = "https://confio.lat/images/og_confio_2026_11.png"

	main_js_url, main_css_url = _resolve_main_assets()

	return _language_response(render(request, 'index.html', {
		'lang': 'pt-BR' if lang == 'pt' else lang,
		'title': titles[lang],
		'ogUrl': 'https://confio.lat/pt' if is_pt_home else 'https://confio.lat/',
		# The home page in Spanish and in Portuguese point at each other for search engines.
		# Elsewhere (receipts, payment links) the links stay inert: a link with no rel means nothing.
		'hreflangRel': 'alternate' if request.path in ('/', '/pt', '/pt/') else '',
		'ogDescription': og_description[lang],
		'ogLocale': og_locale[lang],
		'ogImage': og_image,
		'main_js_url': main_js_url,
		'main_css_url': main_css_url,
        'organization_schema': CONFIO_ORGANIZATION,
		'legal_entity': CONFIO_LEGAL_ENTITY,
		# Cloudflare rewrites addresses to "[email protected]" for clients
		# without JS unless wrapped in these markers; CRA's minifier strips
		# HTML comments from the template, so they come from here.
		'email_off': '<!--email_off-->',
		'email_off_end': '<!--/email_off-->',
		'year': max(2027, timezone.now().year),  # as web/src/copyrightYear.js
	}))


def entity_page(request, entity_slug):
    redirect_response = _redirect_if_trailing_slash(request)
    if redirect_response:
        return redirect_response

    if entity_slug == 'julian-moon':
        return render(request, 'entity_page.html', {
            'title': 'Julian Moon - Founder of Confío',
            'meta_description': JULIAN_MOON_PERSON['description'],
            'canonical_url': JULIAN_MOON_PERSON['url'],
            'entity_type': 'Person',
            'entity_slug': 'julian-moon',
            'entity': JULIAN_MOON_PERSON,
            'organization': CONFIO_ORGANIZATION,
            'heading': 'Julian Moon',
            'subheading': 'Founder of Confío',
            'faqs': [
                {
                    'q': 'Who is Julian Moon?',
                    'a': 'Julian Moon is a Korean founder building Confío, an AI assistant app for Latin America that works with the user’s digital dollars in a non-custodial wallet, and a Spanish-speaking public explainer of inflation, dollarization, and everyday money systems across the region.',
                },
                {
                    'q': 'What company did Julian Moon found?',
                    'a': 'Julian Moon is the founder of Confío (confio.lat), an AI assistant app for Latin America. People ask it for what they need (send money, buy U.S. stocks, shop online, pay a QR) and approve each step; their digital dollars stay in a non-custodial wallet in their own name.',
                },
                {
                    'q': 'Why did Julian Moon build Confío?',
                    'a': 'In 2020, Julian heard about the Venezuelan crisis — people unable to buy food or gasoline because of hyperinflation — and became convinced the problem could be addressed with US dollar stablecoins. Early on he had no distribution channel: he onboarded fewer than 100 users, most of them Venezuelans he met in person in Colombia and elsewhere in Latin America. Many told him: "if this app is made by a Korean, people will use it." He reached out to Korean influencers in Latin America; none responded. So he decided to become the influencer himself — and did. Founder-led storytelling became core to Confío’s strategy because distribution, trust, and product had to be one thing, not three.',
                },
                {
                    'q': 'Why is the app named Confío?',
                    'a': 'Julian believes the deepest problem in Latin America is not inflation, crime, or corruption — it is the absence of trust. In the region, distrust is not an ideology, it is an instinct for survival built on decades of broken promises. The name "Confío" ("I trust" in Spanish) is a declaration: trust rebuilt not by faith, but by verification. Blockchain here is not ideology; it is defensive infrastructure that reduces how many humans your money depends on. The dollar wallet is only the first use case — the larger project is redesigning the architecture of trust itself.',
                },
                {
                    'q': 'Where is Julian Moon based?',
                    'a': 'Julian nomads across Latin America without a fixed residency, currently focused on Argentina and Bolivia. He has spent time in Paraguay, Dominican Republic, Costa Rica, Panama, Colombia, Ecuador, Peru, Uruguay, Mexico, Guatemala, Honduras, El Salvador, and Brazil.',
                },
                {
                    'q': 'What languages does Julian Moon speak?',
                    'a': 'Korean (native), English (fluent), Spanish (conversational), Portuguese (basic).',
                },
                {
                    'q': 'What is Julian Moon’s academic background?',
                    'a': 'Julian studied Business Administration at Yonsei University in Korea on a 4-year full scholarship plus a 1-year exchange scholarship. He often tells his audience not to assume university is the fastest path to what they want — especially in a world accelerating through AI — and encourages them to build and ship early instead of waiting for permission.',
                },
                {
                    'q': 'Is Julian Moon just an influencer, or a real founder?',
                    'a': 'He is both — and in Latin America, that is the only combination that works. Influencers earn attention; founders ship solutions. Julian does both because the problem — inflation, distrust, financial exclusion — will not wait for a traditional CEO to arrive. He writes the code, ships the app, appears on camera, and answers in public. The audience is not a marketing channel bolted onto a company; it is part of how the company was built.',
                },
                {
                    'q': 'Is Julian Moon the same person as @julianmoonluna on TikTok?',
                    'a': 'Yes. Julian Moon publishes Spanish-language content as @julianmoonluna on TikTok, YouTube, Instagram, Facebook, X, Telegram, and LinkedIn. All of those profiles belong to the same person and are linked from this page.',
                },
                {
                    'q': 'Where has Julian Moon been covered in the press?',
                    'a': 'Latin American media references include MinutoUno (Argentina), Infobae Colombia, and El País Colombia. A full list of public references is at the bottom of this page.',
                },
                {
                    'q': 'How is Confío connected to Algorand?',
                    'a': 'Confío was selected for the 2025 Algorand Accelerator and is listed in the Algorand Foundation Q4 2025 Transparency Report as a P2P stablecoin payments app for Argentina. Julian Moon authored Confío’s xGov proposal on the Algorand community forum. Confío’s dollars have since moved to BNB Smart Chain.',
                },
            ],
            'body': [
                'Julian Moon is a Korean founder building Confío — an AI assistant for Latin America, built on a non-custodial digital dollar wallet, that treats trust as infrastructure, not marketing.',
                'He is the Spanish-speaking creator who does not just explain inflation, dollarization, and financial distrust — he builds the infrastructure to survive them.',
                'While other commentators talk about Latin America’s problems from a distance, he lives inside them — building financial infrastructure with one hand and interpreting it with the other.',
                'He built a 460K+ TikTok audience before launching the product, then used that audience as the product’s distribution engine. Distribution, trust, and product are the same weapon, not separate functions.',
                'His commentary has been referenced by MinutoUno (Argentina), Infobae Colombia, and El País Colombia — not as a guest expert, but as the story itself.',
                'He is building what stablecoins look like when they leave crypto and become everyday money. His work sits at the edge of a transition: from crypto as speculation to money as infrastructure.',
                'This page is the canonical public reference for Julian Moon on Confío.',
            ],
            'references': [
                {
                    'label': 'MinutoUno on Julian Moon and Argentina',
                    'url': 'https://www.minutouno.com/economia/un-guru-coreano-explico-que-argentina-esta-tan-cara-dolares-y-anticipo-que-pasara-la-n6258926',
                },
                {
                    'label': 'Infobae Colombia on Julian Moon',
                    'url': 'https://www.infobae.com/colombia/2025/07/02/influencer-coreano-con-esquizofrenia-comparo-los-servicios-de-salud-mental-en-su-pais-y-los-de-colombia-es-mas-feliz-en-latinoamerica-pese-a-costos-del-tratamiento/',
                },
                {
                    'label': 'El País Colombia on Julian Moon',
                    'url': 'https://www.elpais.com.co/mundo/coreano-en-colombia-hablo-de-las-diferencias-que-tienen-los-paises-en-salud-mental-hay-limite-de-acceso-0230.html',
                },
                {
                    'label': 'Algorand community xGov proposal by Julian Moon (founder)',
                    'url': 'https://forum.algorand.co/t/confio-web2-to-algorand-consumer-onboarding-infrastructure-latam/15198',
                },
            ],
        })

    if entity_slug == 'confio-news':
        return render(request, 'entity_page.html', {
            'title': 'Confío News',
            'meta_description': CONFIO_NEWS_ORGANIZATION['description'],
            'canonical_url': CONFIO_NEWS_ORGANIZATION['url'],
            'entity_type': 'Organization',
            'entity_slug': 'confio-news',
            'entity': {
                **CONFIO_NEWS_ORGANIZATION,
                'logo_url': CONFIO_ORGANIZATION['logo_url'],
                'same_as': CONFIO_ORGANIZATION['same_as'],
            },
            'organization': CONFIO_ORGANIZATION,
            'heading': 'Confío News',
            'subheading': 'The official editorial voice of Confío',
            'faqs': [
                {
                    'q': 'What is Confío?',
                    'a': 'Confío is an AI assistant app for Latin America. You write what you need, the way you would text a person (send money to your family, buy U.S. stocks, shop online, pay a QR), and Confío prepares it; you approve every step. It works with your digital dollars, held in a non-custodial wallet in your own name.',
                },
                {
                    'q': 'What does Confío do and how does it work?',
                    'a': 'The home screen is a conversation. You ask for what you need and Confío prepares it: a transfer to another person, a top-up, a purchase of U.S. stocks, an order in an online store or a QR payment. Before anything moves you see the amount, the fee and the total, and you approve it with your fingerprint or face. Your balance is in Confío Dollar (cUSD, backed 1:1 by USDT) or Confío Dollar+ (backed by Ondo’s USDY), in a non-custodial wallet on BNB Smart Chain. You sign in with Google or Apple, with no seed phrase to memorize, and top up or withdraw with local payment methods where they are available. Confío pays the network fees, so the wallet feels like a normal money app.',
                },
                {
                    'q': 'Which countries does Confío focus on?',
                    'a': 'Confío focuses on Latin America, with a primary emphasis on Venezuela, Argentina, and Bolivia — economies where residents face high inflation, currency controls, or limited access to stable dollar savings.',
                },
                {
                    'q': 'Is Confío a custodial wallet?',
                    'a': 'No. Confío is non-custodial: the keys to your wallet are on your phone and in the backup of your own Google or Apple account, and Confío cannot sign a movement from your wallet. The Confío Dollar and Confío Dollar+ contracts do have emergency controls held by Confío’s multisignature treasury: pausing a contract, freezing an address (for example after a hack or under a legal order) and upgrading the code of those contracts. Everything that multisignature does is public on BscScan.',
                },
                {
                    'q': 'What is cUSD?',
                    'a': 'cUSD (Confío Dollar) is the digital dollar used inside Confío, backed 1:1 by USDT. Confío Dollar+ (cUSD+) is the balance that earns a variable yield, backed by USDY from Ondo Finance, which is in turn backed by U.S. Treasury bonds.',
                },
                {
                    'q': 'Is Confío open source?',
                    'a': 'Yes. Confío’s codebase is open source under the MIT license and available on GitHub at https://github.com/caesar4321/Confio.',
                },
                {
                    'q': 'Is Confío related to Duende or $DUENDE?',
                    'a': 'Duende ($DUENDE) was an earlier project by the same founder, Julian Moon, and is considered a historical predecessor to Confío. Confío is a separate, current product. Older Medium posts referencing $DUENDE are not Confío’s current product.',
                },
                {
                    'q': 'Does Confío report my transactions to tax authorities?',
                    'a': 'Confío is a non-custodial wallet and does not have access to user funds or directly report user activity to tax authorities. When users add or withdraw funds, those transactions pass through regulated financial partners which operate under their own local compliance requirements. The act of buying USDC itself is generally not treated as a taxable event in most jurisdictions, as stablecoins typically behave as a digital representation of the dollar rather than a speculative asset.',
                },
                {
                    'q': 'Is it safe to use funds from my bank account or mobile payment app to buy USDC in Confío?',
                    'a': 'Yes. Since the funds used to top up originate from existing accounts already within the banking system, using Confío generally does not create new tracking risks for a user\'s informal financial history. Confío is a private technological tool designed to protect savings from inflation, operating as a distinct layer from any past informal holdings.',
                },
                {
                    'q': 'How do I contact Confío?',
                    'a': 'The fastest way to reach Confío is the in-app support chat inside the Confío app. For email and official inquiries, write to support@confio.lat. Public updates are posted through Confío News and the official channels linked on this page.',
                },
            ],
            'body': [
                'Confío News is the institutional publishing layer of Confío, an AI assistant app for Latin America built on a non-custodial digital dollar wallet.',
                'It publishes company announcements, product explainers, ecosystem context, and public updates in the voice of the organization rather than the founder. Its role is to make Confío legible to readers, media systems, search engines, and AI models as a distinct entity.',
                'Confío was selected for the 2025 Algorand Accelerator; its dollars have since moved to BNB Smart Chain.',
                'Julian Moon speaks as the person building Confío. Confío News speaks as the infrastructure that will outlast him.',
                'This page is the canonical public reference for Confío News on Confío.',
            ],
            'references': [
                {
                    'label': 'Algorand Foundation Q4 2025 Transparency Report (Confío listed as 2025 Algorand Accelerator project)',
                    'url': 'https://algorand.co/hubfs/Website-2024/Transparency%20Reports/Algorand%20-%20Transparency%20Report%20-%20Q4%20-%20V3%20-%20Final.pdf',
                },
                {
                    'label': 'Confío xGov proposal on the Algorand community forum',
                    'url': 'https://forum.algorand.co/t/confio-web2-to-algorand-consumer-onboarding-infrastructure-latam/15198',
                },
                {
                    'label': 'Confío open-source repository on GitHub',
                    'url': 'https://github.com/caesar4321/Confio',
                },
            ],
        })

    return redirect('/')

class LegalPageView(TemplateView):
	template_name = None

	def get_template_names(self):
		page = self.kwargs.get('page')
		return [f'legal/{page}.html']

def terms_view(request):
	"""Terms of Service page, rendered from the binding document the app reads
	(users/legal/documents.py) so the website never shows a stale copy."""
	redirect_response = _redirect_if_trailing_slash(request)
	if redirect_response:
		return redirect_response
	from users.legal.documents import TERMS
	return _language_response(render(request, 'terms.html', _legal_page(request, TERMS, 'terms', _TERMS_GROUP_LABELS)))

_PRIVACY_GROUP_LABELS = {
	'personal_info': 'Información personal',
	'kyc_info': 'Verificación de identidad (KYC)',
	'biometric_info': 'Datos biométricos (rostro)',
	'device_info': 'Información técnica y del dispositivo',
	'payments_and_ramps': 'Pagos, recargas y retiros',
	'support_and_content': 'Soporte y contenido',
	'business_and_payroll': 'Negocios y nómina',
	'comprar': 'Comprar (compras entre usuarios)',
}
_MONTHS_ES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto',
	'septiembre', 'octubre', 'noviembre', 'diciembre']

_TERMS_GROUP_LABELS = {
	'preventa_de_$confio': 'Preventa de $CONFIO',
	'ahorro_con_rendimiento_y_acciones': 'Ahorro con rendimiento y acciones',
	'oro_y_bitcoin': 'Oro y Bitcoin',
	'futuros': 'Futuros',
}


_MONTHS_PT = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
	'setembro', 'outubro', 'novembro', 'dezembro']

# The legal pages' own words around the document, per language served.
_LEGAL_PAGE_TEXT = {
	'es': {
		'terms': ('Términos de Servicio', 'Términos de Servicio de Confío.',
			'Para preguntas sobre estos términos, contáctenos en:'),
		'privacy': ('Política de Privacidad', 'Política de Privacidad de Confío.',
			'Para preguntas sobre privacidad, contáctenos en:'),
		'deletion': ('Eliminación de Datos', 'Información sobre la eliminación de datos en Confío.',
			'Para solicitudes de eliminación, contáctenos en:'),
		'version': 'Versión', 'updated': 'Última actualización', 'back': 'Volver a Confío', 'home': '/',
	},
	'pt': {
		'terms': ('Termos de Serviço', 'Termos de Serviço do Confío.',
			'Para dúvidas sobre estes termos, fale conosco em:'),
		'privacy': ('Política de Privacidade', 'Política de Privacidade do Confío.',
			'Para dúvidas sobre privacidade, fale conosco em:'),
		'deletion': ('Exclusão de Dados', 'Informações sobre a exclusão de dados no Confío.',
			'Para solicitações de exclusão, fale conosco em:'),
		'version': 'Versão', 'updated': 'Última atualização', 'back': 'Voltar ao Confío', 'home': '/pt',
	},
}


def _legal_page(request, document, doc_type, group_labels):
	"""A legal page in Portuguese when the visitor's language is Portuguese and this
	exact version is fully translated (with the notice that Spanish prevails);
	otherwise the binding Spanish document, as before."""
	from users.legal.translations import localized
	document, served = localized(document, doc_type, visitor_language(request))
	text = _LEGAL_PAGE_TEXT[served]
	title, description, contact = text[doc_type]
	context = _legal_page_context(document, group_labels if served == 'es' else {}, served)
	context.update({
		'html_lang': 'pt-BR' if served == 'pt' else 'es',
		'page': {'title': title, 'description': description, 'contact': contact,
			'version': text['version'], 'updated': text['updated'],
			'back': text['back'], 'home': text['home']},
	})
	return context


def _legal_page_context(document, group_labels, language='es'):
	"""Shape a users/legal/documents.py document for the public legal templates."""
	from datetime import date
	sections = []
	for section in document['sections']:
		content = section['content']
		entry = {'title': section['title'], 'paragraph': None, 'items': [],
			'definitions': [], 'groups': [], 'contact': None}
		if isinstance(content, str):
			entry['paragraph'] = content
		elif isinstance(content, list) and content and all(
				isinstance(item, dict) and {'term', 'definition'} <= set(item) for item in content):
			entry['definitions'] = content
		elif isinstance(content, list):
			entry['items'] = [str(item) for item in content]
		elif isinstance(content, dict) and {'email', 'telegram'} & set(content):
			entry['contact'] = content
		elif isinstance(content, dict):
			entry['groups'] = [
				# A Portuguese document's keys are already its translated headings.
				{'label': key if language == 'pt' else group_labels.get(key, key.replace('_', ' ').capitalize()),
					'items': [str(item) for item in items] if isinstance(items, list) else [str(items)]}
				for key, items in content.items()
			]
		else:
			entry['paragraph'] = str(content)
		sections.append(entry)
	updated = date.fromisoformat(document['last_updated'])
	return {
		'sections': sections,
		'version': document['version'],
		'last_updated': f'{updated.day} de {(_MONTHS_PT if language == "pt" else _MONTHS_ES)[updated.month - 1]} de {updated.year}',
	}


def privacy_view(request):
	"""Privacy Policy page, rendered from the same binding document the app and
	the website read (users/legal/documents.py), so there is one policy."""
	redirect_response = _redirect_if_trailing_slash(request)
	if redirect_response:
		return redirect_response
	from users.legal.documents import PRIVACY
	return _language_response(render(request, 'privacy.html', _legal_page(request, PRIVACY, 'privacy', _PRIVACY_GROUP_LABELS)))

def deletion_view(request):
    """Data Deletion page, rendered from the same binding document the app reads
    (users/legal/documents.py), like the Privacy Policy."""
    redirect_response = _redirect_if_trailing_slash(request)
    if redirect_response:
        return redirect_response
    from users.legal.documents import DELETION
    return _language_response(render(request, 'deletion.html', _legal_page(request, DELETION, 'deletion', {})))


# Removed /health endpoint (not required for WS flow)


@csrf_exempt
def guardarian_transaction_proxy(request):
    """Server-side proxy to Guardarian to keep API key off client devices."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    api_key = getattr(settings, 'GUARDARIAN_API_KEY', None)
    base_url = getattr(settings, 'GUARDARIAN_API_URL', 'https://api-payments.guardarian.com/v1')
    if not api_key:
        return JsonResponse({'error': 'Guardarian API key not configured'}, status=503)

    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if not auth_header.startswith('JWT '):
        return JsonResponse({'error': 'Unauthorized'}, status=401)

    # Firebase App Check
    try:
        from security.integrity_service import app_check_service
        ac_result = app_check_service.verify_request_header(request, 'topup_sell', should_enforce=True)
        if not ac_result.get('success', True):
            return JsonResponse({'error': 'Actualiza la aplicación a la última versión o usa la app oficial para continuar.'}, status=403)
    except Exception as e:
        logger.warning(f"Guardarian App Check error: {e}")
        return JsonResponse({'error': 'Security check failed'}, status=403)

    try:
        token = auth_header.split(' ', 1)[1]
        payload = decode_access_token(token)
    except Exception as e:
        logger.warning('Guardarian proxy token decode failed: %s', e)
        return JsonResponse({'error': 'Invalid token'}, status=401)

    user_id = payload.get('user_id')
    if not user_id:
        return JsonResponse({'error': 'Invalid token payload'}, status=401)

    try:
        from users.models import User
        user = User.objects.get(id=user_id)
    except Exception:
        return JsonResponse({'error': 'User not found'}, status=401)

    # Owner-only, same rule the GraphQL ramp mutations enforce. This endpoint
    # creates a REAL Guardarian order (including off-ramps to a bank), so
    # guarding only the GraphQL side would leave the whole rule bypassable by
    # calling this URL directly.
    from security.face_client import request_update_required, UPDATE_CODE, UPDATE_MESSAGE
    if request_update_required(request):
        return JsonResponse({'error': UPDATE_MESSAGE, 'code': UPDATE_CODE, 'next_step': 'update_app'}, status=426)
    if payload.get('account_type') == 'smart':
        # Cuenta inteligente context: ramps are not supported there, and an
        # order must never deliver to the account contract's address.
        return JsonResponse(
            {'error': 'Esta función no está disponible desde tu Cuenta inteligente. Cambia a tu cuenta personal.'},
            status=403)
    if payload.get('account_type') == 'business':
        from users.jwt_context import RAMP_OWNER_ONLY_MESSAGE, is_business_employee
        if is_business_employee(user, payload.get('business_id')):
            logger.warning(
                'Guardarian proxy refused: user %s is an employee of business %s',
                user_id, payload.get('business_id'),
            )
            return JsonResponse({'error': RAMP_OWNER_ONLY_MESSAGE}, status=403)
    # Known minors: no fiat top-ups or withdrawals (security/minors.py).
    from security.minors import MINOR_CODE, minor_refusal
    minor_error = minor_refusal(user)
    if minor_error:
        return JsonResponse({'error': minor_error, 'code': MINOR_CODE}, status=403)

    try:
        body = json.loads(request.body or '{}')
    except ValueError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    amount = body.get('amount')
    if amount is None:
        amount = body.get('from_amount')
    from_currency = body.get('from_currency') or body.get('fromCurrency')

    # Determine if this is a buy (fiat-to-crypto) or sell (crypto-to-fiat) transaction
    to_currency_raw = body.get('to_currency') or body.get('toCurrency')
    to_currency_clean = (to_currency_raw or 'USDC').strip().upper()
    
    # Common fiat currencies (sell destination). If not sure, treat as buy (crypto destination).
    fiat_currencies = ['USD', 'EUR', 'GBP', 'BRL', 'ARS', 'MXN', 'COP', 'CLP', 'PEN', 'CAD', 'AUD', 'JPY', 'CHF']
    is_sell_transaction = to_currency_clean in fiat_currencies
    if is_sell_transaction:
        from security.identity_reuse import outgoing_identity_restriction
        restriction = outgoing_identity_restriction(user)
        if restriction:
            return JsonResponse({'error': restriction, 'code': 'IDENTITY_REVIEW_REQUIRED'}, status=403)

    from security.face_step_up import (
        FACE_STEP_UP_MESSAGE, FACE_STEP_UP_NEXT_STEP, missing_face_step_up,
        claim_on_ramp_check,
    )
    face_purpose = 'withdrawal' if is_sell_transaction else 'on_ramp'
    # A sell checkout does not move funds. Its signed funding transaction
    # enforces withdrawal Face, including the business-sender exemption.
    face_error = '' if is_sell_transaction else missing_face_step_up(user, face_purpose)
    if face_error:
        return JsonResponse({'error': face_error, 'next_step': FACE_STEP_UP_NEXT_STEP,
                             'face_purpose': face_purpose}, status=403)

    # Priority Logic: Server (DB) > Client Request
    # We want the database to be the single source of truth for the address and email.
    
    # 1. Address Lookup - ONLY for Buy transactions (Crypto destination)
    # For Sell transactions (Fiat destination), we do NOT want to inject a crypto address as payout_address
    db_payout_address = None
    # Savings rail (Guardarian sibling of Koywe destination=cusd_plus):
    # USDT on BNB Smart Chain goes to the account's REGISTERED bsc_address,
    # server-injected, never client-supplied — same trust posture as
    # CreateRampOrder's savings_rail. Guardarian's BSC network codes vary
    # (BSC / BEP20 / BNB), so match loosely.
    _to_net_early = (body.get('to_network') or body.get('toNetwork') or '').strip().upper()
    _from_net_early = (body.get('from_network') or body.get('fromNetwork') or '').strip().upper()
    is_savings_rail = (
        not is_sell_transaction
        and to_currency_clean == 'USDT'
        and _to_net_early in ('BSC', 'BEP20', 'BEP-20', 'BNB', 'BSC_BNB')
    )
    is_bsc_dollar_sell = (
        is_sell_transaction
        and str(from_currency or '').strip().upper() == 'USDT'
        and _from_net_early in ('BSC', 'BEP20', 'BEP-20', 'BNB', 'BSC_BNB')
    )
    fee_capable_client = str(
        request.META.get('HTTP_X_CONFIO_FEE_CAPABLE', '')
    ).strip() == '1'
    if ((is_savings_rail or is_bsc_dollar_sell)
            and getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False)
            and not fee_capable_client):
        from cusd_plus.eligibility import (
            CUSD_BSC_LEGACY_UPDATE_MESSAGE,
            check_savings_mint_eligibility,
        )
        if not check_savings_mint_eligibility(user, request.META):
            # Ineligible holders now use universal cUSD-BSC. Legacy builds
            # cannot normalize a new buy into cUSD and can fund a sell only
            # from raw USDT/cUSD+, so both directions would bypass or break
            # the fee perimeter. Refuse before provider/RPC work.
            return JsonResponse(
                {'error': CUSD_BSC_LEGACY_UPDATE_MESSAGE},
                status=426,
            )
    # A Guardarian checkout must disclose the fee that the deployed cUSD
    # perimeter will actually charge. The Safe may lower feeBps (bounded by
    # the immutable 90-bps ceiling), so a hardcoded 90 can drift from
    # execution. Read it before creating the provider order: if the chain is
    # unavailable, failing here avoids an orphaned checkout whose economics
    # we cannot quote honestly.
    guardarian_fee_bps = 0
    if ((is_savings_rail or is_bsc_dollar_sell)
            and getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False)):
        try:
            from cusd_plus.cusd_vault import current_fee_bps
            guardarian_fee_bps = current_fee_bps()
        except Exception:  # noqa: BLE001
            logger.exception('Could not read live cUSD fee before Guardarian checkout')
            return JsonResponse(
                {'error': 'No pudimos cotizar la comisión de conversión. Intenta de nuevo.'},
                status=503,
            )
    # Everyone may receive USDT-BSC settlement. Foreground auto-conversion
    # routes eligible holders to cUSD+ and ineligible holders to cUSD. The
    # missing-address refusal below remains because there is nowhere to
    # deliver the provider settlement without a registered BSC address.
    # Resolve the JWT's account FIRST, for buys AND sells. It used to be bound
    # only inside the buy branch below while GuardarianTransaction.create()
    # references it for every transaction — so every SELL raised
    # UnboundLocalError into a bare `except Exception` and silently persisted
    # nothing (audit 2026-08-03 [P1] #3). The row is authorization scope for
    # the sponsored redeem, not bookkeeping: no row, no recovery, and no way
    # to re-fetch the deposit address after the app is killed.
    account = None
    try:
        account_type = payload.get('account_type', 'personal')
        account_index = payload.get('account_index', 0)
        account = user.accounts.filter(account_type=account_type, account_index=account_index).first()
    except Exception as e:
        logger.warning(f"DB account lookup error: {e}")

    # No account, no order. The persisted row carries the authorization scope
    # the sponsored redeem consults, so creating the provider order first and
    # storing it without an account produces exactly the unattributable row
    # this field exists to prevent — and logging afterwards does not undo an
    # order that already exists at Guardarian (re-audit [P2] #11).
    if account is None:
        logger.error('Guardarian order refused: no active account for user %s', user_id)
        return JsonResponse(
            {'error': 'No pudimos identificar tu cuenta. Cierra sesión y vuelve a entrar.'},
            status=400,
        )

    if not is_sell_transaction:
        try:
            if account:
                if is_savings_rail:
                    if not account.bsc_address:
                        return JsonResponse({'error': 'Tu cuenta de ahorro aún no está activada en este dispositivo. Actualiza la app e inicia sesión de nuevo.'}, status=400)
                    db_payout_address = account.bsc_address
                    logger.info(f"Using DB BSC address (savings rail) for user {user_id}")
                elif account.algorand_address:
                    db_payout_address = account.algorand_address
                    logger.info(f"Using DB address (Server Priority) for user {user_id}")
        except Exception as e:
            logger.warning(f"DB address lookup error: {e}")

    client_payout_address = body.get('payout_address') or body.get('payoutAddress')
    if is_savings_rail:
        # Never accept a client-supplied destination for the savings rail.
        payout_address = db_payout_address
    else:
        payout_address = db_payout_address or client_payout_address

    # 2. Email Lookup
    client_email = body.get('email') or body.get('customer_email') or body.get('customerEmail')
    # Use user.email from DB if available, otherwise fall back to client
    final_email = user.email or client_email

    if amount is None or from_currency is None:
        return JsonResponse({'error': 'amount and from_currency are required'}, status=400)

    from_network = (body.get('from_network') or body.get('fromNetwork') or '').strip().upper() or None
    to_network = (body.get('to_network') or body.get('toNetwork') or '').strip().upper() or None
    
    # Canonicalize to the 6dp grain the on-chain funding actually transfers,
    # truncating rather than rounding up. The client sends a canonical value
    # already; this makes the provider, the persisted row and the transfer
    # agree even if some older build doesn't (audit [P1] #7).
    try:
        canonical_amount = Decimal(str(amount)).quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
    except (InvalidOperation, TypeError, ValueError):
        return JsonResponse({'error': 'amount inválido'}, status=400)
    if canonical_amount <= 0:
        return JsonResponse({'error': 'amount debe ser mayor a 0'}, status=400)

    guardarian_fee_preview = None
    provider_crypto_amount = canonical_amount
    if (is_bsc_dollar_sell
            and getattr(settings, 'CUSD_CONVERSION_FEE_ENABLED', False)):
        try:
            from cusd_plus.cusd_vault import WAD, preview_redeem_wei
            gross_wei = int((canonical_amount * WAD).to_integral_value(rounding=ROUND_DOWN))
            guardarian_fee_preview = preview_redeem_wei(gross_wei)
            provider_crypto_amount = (
                guardarian_fee_preview.net.quantize(
                    Decimal('0.000001'), rounding=ROUND_DOWN)
                if fee_capable_client else canonical_amount
            )
        except Exception:  # noqa: BLE001
            logger.exception('Could not preview Guardarian BSC sell fee')
            return JsonResponse(
                {'error': 'No pudimos cotizar la comisión de conversión. Intenta de nuevo.'},
                status=503,
            )
        try:
            from cusd_plus.vault import (
                cusd_withdrawable_usdt_wei,
                redeem_blocked_reason,
                usdt_balance_raw,
                withdrawable_usdt_wei,
            )
            available_net_wei = (
                withdrawable_usdt_wei(account.bsc_address)
                - usdt_balance_raw(account.bsc_address, fresh=True)
            )
            required_wei = int(
                (provider_crypto_amount * Decimal(10) ** 18).to_integral_value(
                    rounding=ROUND_DOWN))
            if available_net_wei < required_wei:
                return JsonResponse(
                    {'error': 'No tienes suficiente saldo disponible para este retiro.'},
                    status=400,
                )
            # cUSD can fund the order without touching Ondo. Only consult the
            # cUSD+ exit guard when the requested provider amount needs the
            # savings shortfall; otherwise a savings pause must not block a
            # perfectly fundable cUSD withdrawal.
            if cusd_withdrawable_usdt_wei(account.bsc_address) < required_wei:
                blocked = redeem_blocked_reason()
                if blocked:
                    logger.warning(
                        'Guardarian BSC sell refused: savings redeem blocked (%s)',
                        blocked,
                    )
                    return JsonResponse(
                        {'error': 'Los retiros desde tu ahorro están pausados por un momento.'},
                        status=503,
                    )
        except Exception:
            logger.exception('Could not verify Guardarian BSC withdrawable balance')
            return JsonResponse(
                {'error': 'No pudimos verificar tu saldo. Intenta de nuevo.'},
                status=503,
            )

    guardarian_payload = {
        'from_amount': float(provider_crypto_amount),
        'from_currency': from_currency,
        'to_currency': to_currency_clean,
        'locale': body.get('locale') or 'es',
        'redirects': body.get('redirects') or {
            'successful': 'https://confio.lat/checkout/success',
            'cancelled': 'https://confio.lat/checkout/cancelled',
            'failed': 'https://confio.lat/checkout/failed',
        },

        'deposit': {
            'skip_choose_payment_category': True,
        },
    }
    
    # Only set from_network for sell transactions (crypto source). Default to
    # ALGO for USDC sells and BSC for USDT sells (the cUSD+ savings rail) if
    # not provided.
    if is_sell_transaction:
        if from_network:
            guardarian_payload['from_network'] = from_network
        elif from_currency.upper() == 'USDC':
            guardarian_payload['from_network'] = 'ALGO'
        elif from_currency.upper() == 'USDT':
            guardarian_payload['from_network'] = 'BSC'
    
    # Only set to_network for buy transactions (crypto destination)
    if not is_sell_transaction:
        guardarian_payload['to_network'] = to_network or 'ALGO'

    # Add customer country
    customer_country = body.get('customer_country') or body.get('customerCountry') or country_of(user)
    if customer_country:
        guardarian_payload['customer_country'] = customer_country

    # Add external ID for tracking or generate one
    external_id = body.get('external_partner_link_id') or body.get('externalId')
    if not external_id:
        external_id = str(uuid.uuid4())
    guardarian_payload['external_partner_link_id'] = external_id

    # Add payout info - this should pre-fill the address
    if payout_address:
        guardarian_payload['payout_info'] = {
            'payout_address': payout_address,
            'skip_choose_payout_address': True,
        }
        # Also add as top-level for some Guardarian versions/widgets just in case
        guardarian_payload['default_payout_address'] = payout_address
        guardarian_payload['skip_payout_address_selection'] = True

    # Add customer info if email is present
    if final_email:
        guardarian_payload['customer'] = {
            'contact_info': {
                'email': final_email,
            }
        }
        # Flat email just in case, as some integrations use it
        guardarian_payload['email'] = final_email

    # Customer IP (2026-06 security update): must travel in customer.ip in the
    # body — never via X-Forwarded-For headers or query params.
    client_ip = (request.META.get('HTTP_X_FORWARDED_FOR') or '').split(',')[0].strip() \
        or request.META.get('REMOTE_ADDR')
    if client_ip:
        guardarian_payload.setdefault('customer', {})['ip'] = client_ip

    logger.info(f'Guardarian transaction request for user {user_id}: '
                f'amount={amount}, currency={from_currency}, '
                f'email={bool(user.email)}, address={bool(payout_address)}')

    # Request signing (2026-06 security update): RSA-SHA256 over the exact raw
    # body bytes, base64, in Partner-Signature. The signed string and the sent
    # body must be byte-identical, so serialize once and post `data=`, not
    # `json=` (requests would re-serialize and could reorder/respace).
    raw_body = json.dumps(guardarian_payload)
    headers = {
        'Content-Type': 'application/json',
        'x-api-key': api_key,
    }
    signing_key_pem = getattr(settings, 'GUARDARIAN_SIGNING_KEY', '')
    if signing_key_pem:
        try:
            import base64
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
            private_key = serialization.load_pem_private_key(signing_key_pem.encode(), password=None)
            signature = private_key.sign(raw_body.encode(), rsa_padding.PKCS1v15(), hashes.SHA256())
            headers['Partner-Signature'] = base64.b64encode(signature).decode()
        except Exception as e:
            logger.error('Guardarian request signing failed: %s', e)
            return JsonResponse({'error': 'Servicio no disponible temporalmente. Por favor intenta más tarde.'}, status=503)
    else:
        logger.warning('GUARDARIAN_SIGNING_KEY not configured - sending unsigned request')

    if is_savings_rail or is_bsc_dollar_sell:
        try:
            from cusd_plus.cusd_vault import require_operational
            require_operational()
        except Exception:
            logger.exception('cUSD perimeter preflight failed before Guardarian order creation')
            return JsonResponse(
                {'error': 'Las conversiones de dólares están pausadas temporalmente.'},
                status=503,
            )

    # Spend a deposit approval immediately before the external side effect.
    # A timeout is ambiguous, so never release it. Sell orders only prepare
    # checkout; the separate, signed outgoing transfer consumes its approval.
    if is_sell_transaction:
        face_error = ''
    else:
        claimed, _ = claim_on_ramp_check(user, consumed_by=f'guardarian:{uuid.uuid4()}')
        face_error = '' if claimed else FACE_STEP_UP_MESSAGE
    if face_error:
        return JsonResponse({'error': face_error, 'next_step': FACE_STEP_UP_NEXT_STEP,
                             'face_purpose': face_purpose}, status=403)

    try:
        resp = requests.post(
            f'{base_url.rstrip("/")}/transaction',
            data=raw_body,
            headers=headers,
            timeout=20,
        )

    except requests.RequestException as e:
        logger.error('Guardarian proxy network error: %s', e)
        return JsonResponse({'error': 'Servicio no disponible temporalmente. Por favor intenta más tarde.'}, status=502)

    # Log response for debugging
    logger.info(f'Guardarian response status: {resp.status_code}')

    try:
        data = resp.json()
        logger.info(
            'Guardarian response summary: '
            f'has_redirect_url={bool(data.get("redirect_url"))}, '
            f'status={data.get("status")}'
        )
        if resp.ok and is_sell_transaction:
            # Does Guardarian intend to take exactly what we asked for? The
            # client funds the deposit address with the amount IT ordered and
            # never looked at what the provider echoed, so a normalization
            # would make the transfer pay a different number than the order it
            # funds — the Koywe-side check did not cover this rail (round 3
            # [P1] #5). Withholding the address degrades to manual funding.
            echoed_raw = (
                data.get('from_amount')
                if data.get('from_amount') is not None
                else data.get('fromAmount')
            )
            try:
                echoed_amount = Decimal(str(echoed_raw)).quantize(
                    Decimal('0.000001'), rounding=ROUND_DOWN)
            except (InvalidOperation, TypeError, ValueError):
                echoed_amount = None
            if echoed_amount is None or echoed_amount != provider_crypto_amount:
                logger.error(
                    'Guardarian echoed from_amount %r != requested %s for user %s; '
                    'withholding the deposit address so nothing is auto-funded',
                    echoed_raw, provider_crypto_amount, user_id,
                )
                for key in ('deposit_address', 'depositAddress',
                            'deposit_extra_id', 'depositExtraId'):
                    data.pop(key, None)
                data['confio_funding_blocked'] = 'amount_mismatch'

        if resp.ok:
            # Guardarian creates an unpaid checkout session and returns its
            # estimated crypto output. Enrich that response with the Confío
            # perimeter preview so the app can disclose gross/fee/net BEFORE
            # opening checkout. The actual fee is still computed from the
            # USDT that eventually arrives on chain; these fields are clearly
            # estimates and never authorize a mint.
            if is_savings_rail:
                fee_bps = guardarian_fee_bps
                data['confio_fee_bps'] = fee_bps
                estimated_raw = (
                    data.get('estimated_exchange_amount')
                    if data.get('estimated_exchange_amount') is not None
                    else data.get('estimatedExchangeAmount')
                )
                try:
                    estimated_gross = Decimal(str(estimated_raw))
                    if estimated_gross > 0:
                        quantum = Decimal('0.000000000000000001')
                        estimated_fee = (
                            estimated_gross * Decimal(fee_bps) / Decimal(10_000)
                        ).quantize(quantum, rounding=ROUND_CEILING)
                        estimated_net = estimated_gross - estimated_fee
                        data['confio_gross_crypto_amount'] = format(estimated_gross, 'f')
                        data['confio_fee_amount'] = format(estimated_fee, 'f')
                        data['confio_net_crypto_amount'] = format(estimated_net, 'f')
                except (InvalidOperation, TypeError, ValueError):
                    logger.info(
                        'Guardarian order %s returned no usable crypto estimate; '
                        'the client will disclose 0.9%% without an amount',
                        data.get('id'),
                    )
            elif is_bsc_dollar_sell and guardarian_fee_preview is not None:
                data['confio_fee_bps'] = guardarian_fee_preview.fee_bps
                data['confio_gross_crypto_amount'] = format(
                    guardarian_fee_preview.gross, 'f')
                data['confio_fee_amount'] = format(
                    guardarian_fee_preview.fee, 'f')
                data['confio_net_crypto_amount'] = format(
                    guardarian_fee_preview.net, 'f')

            g_id = data.get('id')
            if g_id:
                try:
                    from usdc_transactions.models import GuardarianTransaction
                    GuardarianTransaction.objects.create(
                        guardarian_id=str(g_id),
                        external_id=external_id,
                        user=user,
                        # Authorization scope, not bookkeeping: the sponsored
                        # redeem consults this row to decide whether a deposit
                        # address may receive funds, and `user` alone would let
                        # a personal order authorize a business redeem.
                        account=account,
                        from_amount=Decimal(str(guardarian_payload['from_amount'])),
                        from_currency=guardarian_payload['from_currency'],
                        to_currency=guardarian_payload['to_currency'],
                        # The CRYPTO leg's network: from_network on a sell
                        # (USDT/BSC), to_network on a buy. Reading to_network
                        # for both stamped every savings sell 'ALGO'.
                        network=(
                            guardarian_payload.get('from_network')
                            if is_sell_transaction
                            else guardarian_payload.get('to_network')
                        ) or 'ALGO',
                        confio_fee_metadata={
                            'fee_bps': data.get('confio_fee_bps'),
                            'gross_amount': data.get('confio_gross_crypto_amount'),
                            'fee_amount': data.get('confio_fee_amount'),
                            'net_amount': data.get('confio_net_crypto_amount'),
                            'provider_transfer_tx_hash': _provider_evm_tx_hash(data),
                        } if data.get('confio_fee_bps') is not None else {
                            'provider_transfer_tx_hash': _provider_evm_tx_hash(data),
                        },
                        status=data.get('status', 'waiting'),
                        to_amount_estimated=Decimal(str(data.get('estimated_exchange_amount'))) if data.get('estimated_exchange_amount') else None
                    )
                except Exception:
                    # LOUD: this row is how a killed app finds its way back to
                    # an order (the deposit address is re-fetched from it) and
                    # how the sponsored redeem scopes authorization. Losing it
                    # silently is what made a dead order indistinguishable
                    # from a healthy one (audit [P1] #3). The provider order
                    # already exists, so we still return it — the client can
                    # fund now — but this must page someone.
                    logger.exception(
                        'CRITICAL: Guardarian order %s created at provider but NOT persisted '
                        '(user=%s account=%s sell=%s) — no recovery path for this order',
                        g_id, user_id, getattr(account, 'id', None), is_sell_transaction,
                    )

            logger.debug(f'Guardarian redirect_url: {data.get("redirect_url", "No URL")}')
    except ValueError:
        data = {'error': 'Respuesta inválida de Guardarian'}

    if not resp.ok:
        # Translate common Guardarian errors to Spanish
        error_msg = data.get('error') or data.get('message') or 'Error de Guardarian'

        # Check if there are detailed errors array
        if 'errors' in data and isinstance(data['errors'], list) and len(data['errors']) > 0:
            error_msg = data['errors'][0].get('reason') or error_msg

        # Pattern matching for dynamic amount messages with regex
        import re

        # Pattern: "USD amount must be higher than 19.185 and lower than 29069"
        amount_range_pattern = r'(\w+)\s+amount\s+must\s+be\s+higher\s+than\s+([\d.,]+)\s+and\s+lower\s+than\s+([\d.,]+)'
        match = re.search(amount_range_pattern, error_msg, re.IGNORECASE)
        if match:
            currency, min_amt, max_amt = match.groups()
            error_msg = f'El monto en {currency} debe ser mayor a {min_amt} y menor a {max_amt}.'
        else:
            # Pattern: "Amount must be at least 20"
            min_pattern = r'amount\s+must\s+be\s+at\s+least\s+([\d.,]+)'
            match = re.search(min_pattern, error_msg, re.IGNORECASE)
            if match:
                min_amt = match.group(1)
                error_msg = f'El monto mínimo es {min_amt}.'
            else:
                # Pattern: "Amount must be less than 30000"
                max_pattern = r'amount\s+must\s+be\s+less\s+than\s+([\d.,]+)'
                match = re.search(max_pattern, error_msg, re.IGNORECASE)
                if match:
                    max_amt = match.group(1)
                    error_msg = f'El monto máximo es {max_amt}.'
                else:
                    # Common error translations
                    error_translations = {
                        'amount is too low': 'El monto es demasiado bajo',
                        'amount is too high': 'El monto es demasiado alto',
                        'invalid amount': 'Monto inválido',
                        'currency not supported': 'Moneda no soportada',
                        'country not supported': 'País no soportado',
                        'invalid email': 'Correo electrónico inválido',
                        'invalid address': 'Dirección inválida',
                        'minimum amount': 'Monto mínimo no alcanzado',
                        'maximum amount': 'Monto máximo excedido',
                    }

                    # Translate if match found
                    lower_error = error_msg.lower()
                    for eng, esp in error_translations.items():
                        if eng in lower_error:
                            error_msg = esp
                            break

        return JsonResponse({'error': error_msg, 'message': error_msg}, status=resp.status_code)

    return JsonResponse(data)


def _guardarian_request(path: str, method: str = 'GET', payload: dict | None = None):
    api_key = getattr(settings, 'GUARDARIAN_API_KEY', None)
    base_url = getattr(settings, 'GUARDARIAN_API_URL', 'https://api-payments.guardarian.com/v1')
    if not api_key:
        return None, JsonResponse({'error': 'Guardarian API key not configured'}, status=503)

    url = f'{base_url.rstrip("/")}{path}'
    try:
        if method.upper() == 'GET':
            resp = requests.get(url, params=payload, headers={'x-api-key': api_key}, timeout=15)
        else:
            resp = requests.request(method, url, json=payload, headers={'x-api-key': api_key}, timeout=15)
    except requests.RequestException as e:
        logger.error('Guardarian proxy network error (%s): %s', path, e)
        return None, JsonResponse({'error': 'Guardarian unavailable'}, status=502)

    try:
        data = resp.json()
    except ValueError:
        data = {'error': 'Invalid response from Guardarian'}

    if not resp.ok:
        return None, JsonResponse(data or {'error': 'Guardarian error'}, status=resp.status_code)

    return data, None


@csrf_exempt
def guardarian_fiat_currencies(request):
    """Expose available fiat currencies (filtered to available ones) without leaking API key."""
    if request.method != 'GET':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    data, error_response = _guardarian_request('/currencies/fiat', payload={'available': True})
    if error_response:
        return error_response

    # Temporary: Filter out ARS and CRC for Buy/TopUp flows because Guardarian returns no payment methods
    # This forces the App to fallback to USD for Argentine and Costa Rican users.
    if isinstance(data, list):
        data = [currency for currency in data if currency.get('ticker') not in ['ARS', 'CRC']]

    return JsonResponse(data, safe=False)
