export interface Env {
  LINKS: KVNamespace;
  ANALYTICS: KVNamespace;
  APPLE_APP_ID: string;
  ANDROID_PACKAGE_ID: string;
  IOS_BUNDLE_ID: string;
  APP_STORE_URL: string;
  PLAY_STORE_URL: string;
  LANDING_PAGE_URL: string;
  FUNNEL_INGEST_URL?: string;
  FUNNEL_INGEST_SECRET?: string;
  ADMIN_USERNAME: string;
  ADMIN_PASSWORD: string;
}

interface LinkData {
  payload: string;
  type: 'referral' | 'influencer' | 'deeplink' | 'achievement' | 'testflight';
  createdAt: string;
  clicks: number;
  metadata?: Record<string, any>;
}

interface AnalyticsEvent {
  timestamp: string;
  userAgent: string;
  ip: string;
  country: string;
  platform: 'ios' | 'android' | 'desktop' | 'unknown';
  slug: string;
  referer?: string;
}

function inferReferralChannel(url: URL, referer: string): string {
  const explicitSource = (url.searchParams.get('utm_source') || url.searchParams.get('source') || '').toLowerCase();
  if (explicitSource) return explicitSource.slice(0, 32);

  const ref = referer.toLowerCase();
  if (ref.includes('instagram')) return 'instagram';
  if (ref.includes('youtube') || ref.includes('youtu.be')) return 'youtube';
  if (ref.includes('tiktok')) return 'tiktok';
  if (ref.includes('whatsapp')) return 'whatsapp';
  if (ref.includes('facebook')) return 'facebook';
  if (ref.includes('twitter') || ref.includes('x.com')) return 'x';
  if (ref.includes('google')) return 'google';
  return 'direct';
}

function collectUtmParams(url: URL): Record<string, string> {
  const utm: Record<string, string> = {};
  for (const key of ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term']) {
    const value = (url.searchParams.get(key) || '').trim();
    if (value) {
      utm[key] = value.slice(0, 128);
    }
  }
  return utm;
}

function collectClickParams(url: URL): Record<string, string> {
  const params: Record<string, string> = {};
  for (const key of ['ttclid', 'fbclid', 'gclid']) {
    const value = (url.searchParams.get(key) || '').trim();
    if (value) {
      params[key] = value.slice(0, 256);
    }
  }
  return params;
}

function isPreviewBotUserAgent(userAgent: string): boolean {
  const ua = userAgent.toLowerCase();
  if (!ua) return false;

  const botSignals = [
    'facebookexternalhit',
    'facebot',
    'whatsapp',
    'telegrambot',
    'slackbot',
    'discordbot',
    'linkedinbot',
    'twitterbot',
    'skypeuripreview',
    'googleinspectiontool',
    'applebot',
    'bot',
    'crawler',
    'spider',
    'preview',
    'scrapy',
    'security-polaris',
    'python-requests',
    'curl/',
    'wget/',
    'headlesschrome',
  ];

  return botSignals.some((signal) => ua.includes(signal));
}

async function deriveInviteSessionId(clientIP: string): Promise<string> {
  if (!clientIP || clientIP === 'unknown') return '';
  const data = new TextEncoder().encode(`invite:${clientIP}`);
  const digest = await crypto.subtle.digest('SHA-256', data);
  const bytes = Array.from(new Uint8Array(digest)).slice(0, 16);
  return bytes.map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function deriveClickDedupeKey(parts: Array<string | undefined>): Promise<string> {
  const data = new TextEncoder().encode(parts.map((part) => part || '').join('|'));
  const digest = await crypto.subtle.digest('SHA-256', data);
  const bytes = Array.from(new Uint8Array(digest)).slice(0, 16);
  return bytes.map((b) => b.toString(16).padStart(2, '0')).join('');
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);

    // Handle apple-app-site-association
    if (url.pathname === '/.well-known/apple-app-site-association' ||
      url.pathname === '/apple-app-site-association') {
      const appleConfig = {
        applinks: {
          apps: [],
          details: [
            {
              appID: `${env.APPLE_APP_ID}.${env.IOS_BUNDLE_ID}`,
              paths: [
                "/@",
                "/@*",
                "/app/*",
                "/referral/*",
                "/achievement/*",
                "/influencer/*",
                "/*"
              ]
            }
          ]
        }
      } as const;

      return new Response(JSON.stringify(appleConfig, null, 2), {
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'public, max-age=300'
        }
      });
    }

    // [NEW] Handle Invite Links: /invite/[referralCode]
    // This logic replaces the separate invite_worker.js
    if (url.pathname.startsWith('/invite/')) {
      const referralCode = url.pathname.split('/')[2];
      if (referralCode) {
        const userAgent = request.headers.get('user-agent') || '';
        const isPreviewBot = isPreviewBotUserAgent(userAgent);

        const clientIP = request.headers.get('cf-connecting-ip') || 'unknown';
        const platform = detectPlatform(userAgent);
        const country = ((request.cf as any)?.country || '').toUpperCase();
        const referer = request.headers.get('referer') || '';
        const inviteSessionId = await deriveInviteSessionId(clientIP);
        const channel = inferReferralChannel(url, referer);
        const utmParams = collectUtmParams(url);
        const clickParams = collectClickParams(url);
        const invitationId = (url.searchParams.get('invitation_id') || '').slice(0, 64);
        const hasInvitationId = Boolean(invitationId);
        const dedupeKey = await deriveClickDedupeKey([
          clientIP,
          userAgent,
          referralCode,
          channel,
          platform,
          hasInvitationId ? 'send_invite' : 'referral_link',
          invitationId,
        ]);
        const attributionPayload = {
          code: referralCode,
          click_id: dedupeKey,
          session_id: inviteSessionId,
          source_type: hasInvitationId ? 'send_invite' : 'referral_link',
          channel,
          platform: platform === 'desktop' ? 'web' : platform,
          country,
          path: url.pathname,
          invitation_id: invitationId,
          ...utmParams,
          ...clickParams,
        };

        const dedupeKvKey = `click_dedupe:${dedupeKey}`;
        const funnelIngestUrl = env.FUNNEL_INGEST_URL || '';
        const funnelIngestSecret = env.FUNNEL_INGEST_SECRET || '';
        const shouldConsiderTracking = !isPreviewBot && Boolean(funnelIngestUrl && funnelIngestSecret);
        const alreadyTracked = shouldConsiderTracking
          ? await env.ANALYTICS.get(dedupeKvKey)
          : null;
        const shouldTrackClick = shouldConsiderTracking && !alreadyTracked;

        if (shouldTrackClick) {
          // Store IP fingerprint for mobile deferred attribution only for first-seen
          // clicks. Duplicate previews/refreshes inside the dedupe window should not
          // burn another LINK write.
          if (clientIP !== 'unknown' && (platform === 'ios' || platform === 'android')) {
            await env.LINKS.put(`ip_ref:${clientIP}`, JSON.stringify(attributionPayload), { expirationTtl: 3600 });
          }

          await env.ANALYTICS.put(dedupeKvKey, '1', { expirationTtl: 600 });
          ctx.waitUntil(
            fetch(funnelIngestUrl, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                'X-Funnel-Secret': funnelIngestSecret,
              },
              body: JSON.stringify({
                event_name: hasInvitationId ? 'invite_link_clicked' : 'referral_link_clicked',
                session_id: inviteSessionId,
                country,
                platform: platform === 'desktop' ? 'web' : platform,
                source_type: hasInvitationId ? 'send_invite' : 'referral_link',
                channel,
                properties: {
                  referral_code: referralCode,
                  invitation_id: invitationId,
                  path: url.pathname,
                  ...utmParams,
                  ...clickParams,
                  client_ip_address: clientIP === 'unknown' ? '' : clientIP,
                  referer,
                  click_id: dedupeKey,
                  click_dedupe_key: dedupeKey,
                  user_agent: userAgent.slice(0, 255),
                },
              }),
            }).catch(() => {
              // Allow retry if the async ingest failed before reaching Django.
              ctx.waitUntil(env.ANALYTICS.delete(dedupeKvKey).catch(() => undefined));
              return undefined;
            })
          );
        }

        let redirectUrl = `${env.LANDING_PAGE_URL}?invite=${referralCode}`;
        if (platform === 'android') {
          const playReferrerParams: Record<string, string> = {
            referral_code: referralCode,
            // Legacy app builds read utm_content as the referral code.
            utm_content: referralCode,
            click_id: dedupeKey,
            session_id: inviteSessionId,
            source_type: hasInvitationId ? 'send_invite' : 'referral_link',
            channel,
            platform,
            country,
          };
          for (const [key, value] of Object.entries(utmParams)) {
            if (key === 'utm_content') {
              playReferrerParams.ad_utm_content = value;
            } else {
              playReferrerParams[key] = value;
            }
          }
          for (const [key, value] of Object.entries(clickParams)) {
            playReferrerParams[key] = value;
          }
          if (invitationId) {
            playReferrerParams.invitation_id = invitationId;
          }
          const playReferrer = new URLSearchParams(playReferrerParams).toString();
          redirectUrl = `${env.PLAY_STORE_URL}&referrer=${encodeURIComponent(playReferrer)}`;
        } else if (platform === 'ios') {
          redirectUrl = env.APP_STORE_URL;
        }

        const html = `<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>Confío: pedíselo y listo</title>
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="Confío">
  <meta property="og:locale" content="es_LA">
  <meta property="og:title" content="Confío: pedíselo y listo">
  <meta property="og:description" content="Escribile a Confío lo que necesitás: mandar plata a tu familia, pagar en la moneda de tu país o comprar acciones de EE.UU. Vos aprobás cada paso.">
  <meta property="og:image" content="https://confio.lat/images/og_confio_2026_11.png">
  <meta property="og:image:width" content="1200">
  <meta property="og:image:height" content="630">
  <meta property="og:image:type" content="image/png">
  <meta property="og:image:alt" content="Confío en vos. Pedíselo y listo.">
  <meta property="og:url" content="${url.href}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="Confío: pedíselo y listo">
  <meta name="twitter:description" content="Escribile a Confío lo que necesitás: mandar plata a tu familia, pagar en la moneda de tu país o comprar acciones de EE.UU. Vos aprobás cada paso.">
  <meta name="twitter:image" content="https://confio.lat/images/og_confio_2026_11.png">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <script>
    window.location.href = "${redirectUrl}";
  </script>
</head>
<body>
  <p>Redirigiendo a Confío...</p>
  <a href="${redirectUrl}">Click aquí si no eres redirigido</a>
</body>
</html>`;

        return new Response(html, {
          headers: { 'Content-Type': 'text/html;charset=UTF-8' }
        });
      }
    }

    // [NEW] API endpoint to check referral by IP (for iOS deferred deep linking)
    if (url.pathname === '/api/check-referral') {
      const clientIP = request.headers.get('cf-connecting-ip') || 'unknown';
      const raw = await env.LINKS.get(`ip_ref:${clientIP}`);
      let code: string | null = raw || null;
      let attribution: Record<string, any> | null = null;
      if (raw) {
        try {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === 'object') {
            attribution = parsed;
            code = typeof parsed.code === 'string' ? parsed.code : null;
          }
        } catch {
          code = raw;
        }
      }

      return new Response(JSON.stringify({
        code: code || null,
        type: 'fingerprint',
        attribution,
      }), {
        headers: {
          'Content-Type': 'application/json',
          'Access-Control-Allow-Origin': '*'
        }
      });
    }

    // Handle API endpoints
    if (url.pathname.startsWith('/api/')) {
      return handleAPI(request, env, url);
    }

    // Handle admin UI with obscure URL
    if (url.pathname === '/dashboard-x7k9m2p5' || url.pathname === '/dashboard-x7k9m2p5/') {
      // Check if credentials are configured
      if (!env.ADMIN_USERNAME || !env.ADMIN_PASSWORD) {
        return new Response('Admin panel not configured', { status: 503 });
      }

      // Check basic auth
      const authHeader = request.headers.get('Authorization');
      const expectedAuth = 'Basic ' + btoa(`${env.ADMIN_USERNAME}:${env.ADMIN_PASSWORD}`);

      if (authHeader !== expectedAuth) {
        return new Response('Unauthorized', {
          status: 401,
          headers: {
            'WWW-Authenticate': 'Basic realm="Restricted Area"'
          }
        });
      }

      // Serve admin HTML directly
      const adminHTML = await getAdminHTML();
      return new Response(adminHTML, {
        headers: {
          'Content-Type': 'text/html; charset=utf-8',
          'Cache-Control': 'no-cache',
          'X-Robots-Tag': 'noindex, nofollow'
        }
      });
    }

    // Handle root domain - pass through to origin server
    if (url.pathname === '/' || url.pathname === '') {
      // Pass through to the origin Django server
      return fetch(request);
    }

    // Extract slug from path
    const slug = url.pathname.slice(1).split('/')[0];

    // Validate slug format (alphanumeric with hyphens, 2-20 chars)
    if (!slug || !/^[a-zA-Z0-9-]{2,20}$/.test(slug)) {
      // Pass through to origin for non-shortlink paths
      return fetch(request);
    }

    // Get link data from KV (with safe fallback for some first-party slugs)
    let linkData: LinkData | null = null;
    const linkDataStr = await env.LINKS.get(slug);
    if (linkDataStr) {
      linkData = JSON.parse(linkDataStr) as LinkData;
    } else {
      // Fallbacks for predefined first-party slugs when KV hasn't been warmed up yet
      const fallbackMap: Record<string, LinkData> = {
        youtube: {
          payload: 'youtube-channel',
          type: 'testflight',
          createdAt: new Date().toISOString(),
          clicks: 0,
          metadata: { campaign: 'youtube-channel', source: 'youtube', medium: 'video', description: 'YouTube channel (platform-aware)' },
        },
      };
      if (fallbackMap[slug]) {
        linkData = fallbackMap[slug];
        // Persist fallback to KV for future requests
        ctx.waitUntil(env.LINKS.put(slug, JSON.stringify(linkData)));
      } else {
        // Pass through to origin if link not found - let Django handle it
        return fetch(request);
      }
    }

    // Detect platform
    const userAgent = request.headers.get('user-agent') || '';
    const platform = detectPlatform(userAgent);

    // Log analytics asynchronously
    ctx.waitUntil(logAnalytics(env, {
      timestamp: new Date().toISOString(),
      userAgent,
      ip: request.headers.get('cf-connecting-ip') || 'unknown',
      country: request.headers.get('cf-ipcountry') || 'unknown',
      platform,
      slug,
      referer: request.headers.get('referer') || undefined
    }));

    // Increment click count
    ctx.waitUntil(incrementClicks(env, slug, linkData));

    // Generate redirect URL based on platform
    const redirectUrl = getRedirectUrl(platform, linkData, env);

    return Response.redirect(redirectUrl, 302);
  },
};

function detectPlatform(userAgent: string): 'ios' | 'android' | 'desktop' | 'unknown' {
  const ua = userAgent.toLowerCase();

  if (/iphone|ipad|ipod/.test(ua)) return 'ios';
  if (/android/.test(ua)) return 'android';
  if (/windows|mac|linux/.test(ua)) return 'desktop';

  return 'unknown';
}

function getRedirectUrl(platform: string, linkData: LinkData, env: Env): string {
  const encodedPayload = encodeURIComponent(linkData.payload);

  switch (platform) {
    case 'ios':
      // Send iOS users to App Store
      return `${env.APP_STORE_URL}?referrer=${encodedPayload}`;

    case 'android':
      // Android Play Store with referrer parameter
      return `${env.PLAY_STORE_URL}&referrer=${encodedPayload}`;

    default:
      // Desktop - redirect to landing page with campaign data
      return `${env.LANDING_PAGE_URL}?c=${encodedPayload}&t=${linkData.type}`;
  }
}

async function incrementClicks(env: Env, slug: string, linkData: LinkData): Promise<void> {
  linkData.clicks = (linkData.clicks || 0) + 1;
  await env.LINKS.put(slug, JSON.stringify(linkData));
}

async function logAnalytics(env: Env, event: AnalyticsEvent): Promise<void> {
  const key = `${event.slug}:${Date.now()}:${Math.random().toString(36).substr(2, 9)}`;
  await env.ANALYTICS.put(key, JSON.stringify(event), {
    expirationTtl: 90 * 24 * 60 * 60 // 90 days
  });
}

async function handleAPI(request: Request, env: Env, url: URL): Promise<Response> {
  const path = url.pathname;

  // CORS headers for API
  const corsHeaders = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, PUT, DELETE, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    'Content-Type': 'application/json'
  };

  // Handle preflight
  if (request.method === 'OPTIONS') {
    return new Response(null, { headers: corsHeaders });
  }

  // Check authentication for all API endpoints
  const authHeader = request.headers.get('Authorization');
  const expectedAuth = 'Basic ' + btoa(`${env.ADMIN_USERNAME}:${env.ADMIN_PASSWORD}`);

  if (authHeader !== expectedAuth) {
    return new Response(
      JSON.stringify({ error: 'Unauthorized' }),
      {
        status: 401,
        headers: {
          ...corsHeaders,
          'WWW-Authenticate': 'Basic realm="API Access"'
        }
      }
    );
  }

  try {
    // Create link endpoint
    if (path === '/api/links' && request.method === 'POST') {
      const body = await request.json() as {
        slug?: string;
        payload: string;
        type: LinkData['type'];
        metadata?: Record<string, any>;
      };

      // Generate slug if not provided
      const slug = body.slug || generateSlug();

      // Validate slug availability
      const existing = await env.LINKS.get(slug);
      if (existing) {
        return new Response(
          JSON.stringify({ error: 'Slug already exists' }),
          { status: 409, headers: corsHeaders }
        );
      }

      // Create link data
      const linkData: LinkData = {
        payload: body.payload,
        type: body.type,
        createdAt: new Date().toISOString(),
        clicks: 0,
        metadata: body.metadata
      };

      await env.LINKS.put(slug, JSON.stringify(linkData));

      return new Response(
        JSON.stringify({
          slug,
          shortUrl: `https://confio.lat/${slug}`,
          data: linkData
        }),
        { status: 201, headers: corsHeaders }
      );
    }

    // List all links
    if (path === '/api/links' && request.method === 'GET') {
      const linksList = await env.LINKS.list();
      const links = await Promise.all(
        linksList.keys.map(async (key) => {
          const dataStr = await env.LINKS.get(key.name);
          if (!dataStr) return null;

          const data = JSON.parse(dataStr);
          return {
            slug: key.name,
            shortUrl: `https://confio.lat/${key.name}`,
            ...data
          };
        })
      );

      return new Response(
        JSON.stringify({
          links: links.filter(Boolean),
          total: links.filter(Boolean).length
        }),
        { headers: corsHeaders }
      );
    }

    // Get link stats
    if (path.startsWith('/api/links/') && request.method === 'GET') {
      const slug = path.split('/')[3];
      const linkDataStr = await env.LINKS.get(slug);

      if (!linkDataStr) {
        return new Response(
          JSON.stringify({ error: 'Link not found' }),
          { status: 404, headers: corsHeaders }
        );
      }

      const linkData = JSON.parse(linkDataStr);

      // Get recent analytics
      const analyticsKeys = await env.ANALYTICS.list({ prefix: `${slug}:` });
      const analytics = await Promise.all(
        analyticsKeys.keys.slice(0, 100).map(key =>
          env.ANALYTICS.get(key.name).then(data => data ? JSON.parse(data) : null)
        )
      );

      return new Response(
        JSON.stringify({
          slug,
          shortUrl: `https://confio.lat/${slug}`,
          data: linkData,
          recentClicks: analytics.filter(Boolean)
        }),
        { headers: corsHeaders }
      );
    }

    return new Response(
      JSON.stringify({ error: 'Not found' }),
      { status: 404, headers: corsHeaders }
    );

  } catch (error) {
    return new Response(
      JSON.stringify({ error: 'Internal server error' }),
      { status: 500, headers: corsHeaders }
    );
  }
}

function generateSlug(length: number = 6): string {
  const chars = 'abcdefghijklmnopqrstuvwxyz0123456789';
  let slug = '';
  for (let i = 0; i < length; i++) {
    slug += chars[Math.floor(Math.random() * chars.length)];
  }
  return slug;
}

async function getAdminHTML(): Promise<string> {
  return `<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Confio Link Admin</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #f5f5f5;
            padding: 20px;
        }
        
        .container {
            max-width: 800px;
            margin: 0 auto;
            background: white;
            padding: 30px;
            border-radius: 12px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        
        h1 {
            color: #34d399;
            margin-bottom: 30px;
        }
        
        .form-group {
            margin-bottom: 20px;
        }
        
        label {
            display: block;
            margin-bottom: 5px;
            font-weight: 600;
            color: #333;
        }
        
        input, select, textarea {
            width: 100%;
            padding: 10px;
            border: 1px solid #ddd;
            border-radius: 6px;
            font-size: 16px;
        }
        
        button {
            background: #34d399;
            color: white;
            border: none;
            padding: 12px 24px;
            border-radius: 6px;
            font-size: 16px;
            font-weight: 600;
            cursor: pointer;
            transition: background 0.2s;
        }
        
        button:hover {
            background: #2dc385;
        }
        
        .result {
            margin-top: 20px;
            padding: 20px;
            background: #f0fdf4;
            border: 1px solid #34d399;
            border-radius: 6px;
            display: none;
        }
        
        .link-display {
            display: flex;
            align-items: center;
            gap: 10px;
            margin-top: 10px;
        }
        
        .link-url {
            flex: 1;
            padding: 10px;
            background: white;
            border: 1px solid #ddd;
            border-radius: 6px;
            font-family: monospace;
        }
        
        .copy-btn {
            background: #6b7280;
        }
        
        .copy-btn:hover {
            background: #4b5563;
        }
        
        .stats {
            margin-top: 40px;
        }
        
        .stat-item {
            background: #f9fafb;
            padding: 15px;
            border-radius: 6px;
            margin-bottom: 10px;
        }
        
        .error {
            color: #dc2626;
            margin-top: 10px;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>🔗 Confio Link Manager</h1>
        
        <form id="linkForm">
            <div class="form-group">
                <label for="type">Tipo de enlace</label>
                <select id="type" required>
                    <option value="referral">Referido (48h window)</option>
                    <option value="influencer">Influencer TikTok</option>
                    <option value="achievement">Logro específico</option>
                    <option value="deeplink">Deep link general</option>
                </select>
            </div>
            
            <div class="form-group">
                <label for="payload">Payload (datos del enlace)</label>
                <input type="text" id="payload" placeholder="ej: tiktok|@usuario123" required>
                <small style="color: #6b7280;">Formato: tipo|identificador</small>
            </div>
            
            <div class="form-group">
                <label for="slug">Slug personalizado (opcional)</label>
                <input type="text" id="slug" placeholder="ej: promo2024" pattern="[a-zA-Z0-9-]{4,20}">
                <small style="color: #6b7280;">4-20 caracteres alfanuméricos y guiones. Se genera automáticamente si se deja vacío.</small>
            </div>
            
            <div class="form-group">
                <label for="metadata">Metadata (JSON opcional)</label>
                <textarea id="metadata" rows="3" placeholder='{"campaign": "whatsapp-beta", "creator": "marketing"}'></textarea>
            </div>
            
            <button type="submit">Crear enlace corto</button>
        </form>
        
        <div id="result" class="result">
            <h3>✅ ¡Enlace creado!</h3>
            <div class="link-display">
                <input type="text" class="link-url" id="shortUrl" readonly>
                <button class="copy-btn" onclick="copyLink()">Copiar</button>
            </div>
            <p style="margin-top: 10px; color: #6b7280;">
                Este enlace detectará automáticamente la plataforma del usuario y lo redirigirá apropiadamente.
            </p>
        </div>
        
        <div id="error" class="error"></div>
        
        <div class="stats">
            <h2>📊 Verificar estadísticas</h2>
            <div class="form-group">
                <label for="checkSlug">Slug a verificar</label>
                <input type="text" id="checkSlug" placeholder="ej: promo2024">
            </div>
            <button onclick="checkStats()">Ver estadísticas</button>
            
            <div id="statsResult" style="margin-top: 20px;"></div>
        </div>
    </div>
    
    <script>
        const API_BASE = window.location.origin + '/api';
        
        document.getElementById('linkForm').addEventListener('submit', async (e) => {
            e.preventDefault();
            
            const type = document.getElementById('type').value;
            const payload = document.getElementById('payload').value;
            const slug = document.getElementById('slug').value;
            const metadataStr = document.getElementById('metadata').value;
            
            let metadata = {};
            if (metadataStr) {
                try {
                    metadata = JSON.parse(metadataStr);
                } catch (err) {
                    showError('Metadata JSON inválido');
                    return;
                }
            }
            
            try {
                const response = await fetch(\`\${API_BASE}/links\`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        type,
                        payload,
                        slug: slug || undefined,
                        metadata
                    })
                });
                
                const data = await response.json();
                
                if (response.ok) {
                    document.getElementById('shortUrl').value = data.shortUrl;
                    document.getElementById('result').style.display = 'block';
                    document.getElementById('error').textContent = '';
                    document.getElementById('linkForm').reset();
                } else {
                    showError(data.error || 'Error al crear el enlace');
                }
            } catch (err) {
                showError('Error de conexión');
            }
        });
        
        function copyLink() {
            const urlInput = document.getElementById('shortUrl');
            urlInput.select();
            document.execCommand('copy');
            
            const btn = event.target;
            const originalText = btn.textContent;
            btn.textContent = '¡Copiado!';
            setTimeout(() => {
                btn.textContent = originalText;
            }, 2000);
        }
        
        async function checkStats() {
            const slug = document.getElementById('checkSlug').value;
            if (!slug) return;
            
            try {
                const response = await fetch(\`\${API_BASE}/links/\${slug}\`);
                const data = await response.json();
                
                if (response.ok) {
                    const statsHtml = \`
                        <div class="stat-item">
                            <strong>URL:</strong> \${data.shortUrl}<br>
                            <strong>Tipo:</strong> \${data.data.type}<br>
                            <strong>Payload:</strong> \${data.data.payload}<br>
                            <strong>Clicks:</strong> \${data.data.clicks}<br>
                            <strong>Creado:</strong> \${new Date(data.data.createdAt).toLocaleString()}<br>
                            \${data.data.metadata ? \`<strong>Metadata:</strong> \${JSON.stringify(data.data.metadata)}\` : ''}
                        </div>
                        <h3>Últimos clicks:</h3>
                        \${data.recentClicks.map(click => \`
                            <div class="stat-item">
                                \${new Date(click.timestamp).toLocaleString()} - 
                                \${click.platform} - 
                                \${click.country}
                            </div>
                        \`).join('')}
                    \`;
                    document.getElementById('statsResult').innerHTML = statsHtml;
                } else {
                    document.getElementById('statsResult').innerHTML = 
                        \`<div class="error">Enlace no encontrado</div>\`;
                }
            } catch (err) {
                document.getElementById('statsResult').innerHTML = 
                    \`<div class="error">Error al cargar estadísticas</div>\`;
            }
        }
        
        function showError(message) {
            document.getElementById('error').textContent = message;
            document.getElementById('result').style.display = 'none';
        }
    </script>
</body>
</html>`;
}
