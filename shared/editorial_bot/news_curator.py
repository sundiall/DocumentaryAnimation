import asyncio
import datetime
import html
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import quote
import httpx
from google import genai
from google.genai import types

from .config import GEMINI_MODEL

logger = logging.getLogger("news_curator")

# Authoritative feeds strictly covering Science, Technology, and Engineering
FEEDS = [
    {
        "name": "Google Notícias Brasil (Ciência)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGRqTVhZU0FtVnVHZ0pMVWlnQVAB?hl=pt-BR&gl=BR&ceid=BR:pt-419",
        "region": "Brasil"
    },
    {
        "name": "Google Notícias Brasil (Tecnologia)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGRqTVhZU0FtdHZHZ0pMVWlnQVAB?hl=pt-BR&gl=BR&ceid=BR:pt-419",
        "region": "Brasil"
    },
    {
        "name": "BBC News (Science & Environment)",
        "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
        "region": "Global"
    },
    {
        "name": "BBC News (Technology)",
        "url": "https://feeds.bbci.co.uk/news/technology/rss.xml",
        "region": "Global"
    },
    {
        "name": "Google News (Science)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRFp0Y1RjU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
        "region": "Global"
    },
    {
        "name": "Google News (Technology)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGRqTVhZU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
        "region": "Global"
    },
    {
        "name": "Ars Technica",
        "url": "https://feeds.arstechnica.com/arstechnica/index",
        "region": "Global"
    },
    {
        "name": "MIT Technology Review",
        "url": "https://www.technologyreview.com/feed/",
        "region": "Global"
    },
    {
        "name": "IEEE Spectrum",
        "url": "https://spectrum.ieee.org/feeds/feed.rss",
        "region": "Global"
    },
    {
        "name": "ScienceDaily (Science & Tech)",
        "url": "https://www.sciencedaily.com/rss/top/science.xml",
        "region": "Global"
    }
]

def clean_html(raw_html: str) -> str:
    cleantext = re.sub(r'<.*?>', '', raw_html or '')
    return html.unescape(cleantext).strip()


_UA_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"}


def _decode_gnews_batchexecute(html_text: str) -> Optional[tuple]:
    m_sig = re.search(r'data-n-a-sg="([^"]+)"', html_text)
    m_ts = re.search(r'data-n-a-ts="([^"]+)"', html_text)
    m_id = re.search(r'data-n-a-id="([^"]+)"', html_text)
    if not (m_sig and m_ts and m_id):
        return None
    sg, ts, aid = m_sig.group(1), m_ts.group(1), m_id.group(1)
    payload = json.dumps([[["Fbv4je", json.dumps([
        "garturlreq",
        [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
         "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
        aid, int(ts), sg
    ]), None, "generic"]]])
    return f"f.req={quote(payload)}"


def _extract_garturlres(resp_text: str) -> Optional[str]:
    m = re.search(r'\["garturlres","(https?://[^"]+)"', resp_text.replace('\\"', '"'))
    if m:
        decoded = m.group(1)
        if "news.google.com" not in decoded:
            return decoded
    return None


def resolve_real_url_sync(url: str, timeout: float = 8.0) -> str:
    """Resolve Google News RSS wrapper URLs or HTTP redirects to the real publisher URL."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return url
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=_UA_HEADERS) as client:
            if "news.google.com/" in url:
                r = client.get(url)
                if "news.google.com/" not in str(r.url):
                    return str(r.url)
                body = _decode_gnews_batchexecute(r.text)
                if body:
                    post_resp = client.post(
                        "https://news.google.com/_/DotsSplashUi/data/batchexecute",
                        headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                        content=body,
                    )
                    decoded = _extract_garturlres(post_resp.text)
                    if decoded:
                        return decoded
                return url
            r = client.head(url)
            return str(r.url)
    except Exception:
        return url


async def resolve_real_url(url: str, timeout: float = 8.0) -> str:
    """Async wrapper to resolve Google News RSS wrapper URLs or HTTP redirects."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return url
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=_UA_HEADERS) as client:
            if "news.google.com/" in url:
                r = await client.get(url)
                if "news.google.com/" not in str(r.url):
                    return str(r.url)
                body = _decode_gnews_batchexecute(r.text)
                if body:
                    post_resp = await client.post(
                        "https://news.google.com/_/DotsSplashUi/data/batchexecute",
                        headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                        content=body,
                    )
                    decoded = _extract_garturlres(post_resp.text)
                    if decoded:
                        return decoded
                return url
            r = await client.head(url)
            return str(r.url)
    except Exception:
        return url

class NewsCurator:
    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY não encontrada no ambiente.")
        self.gemini_client = genai.Client(api_key=self.api_key)

    async def fetch_real_news(
        self,
        max_items_per_feed: int = 12,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
        topic_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        all_items = []
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        feed_logs = []
        if topic_query and topic_query.strip():
            q = quote(topic_query.strip())
            feeds_to_query = [
                {"name": f"Google News PT ({topic_query.strip()})", "url": f"https://news.google.com/rss/search?q={q}&hl=pt-BR&gl=BR&ceid=BR:pt-419", "region": "BR"},
                {"name": f"Google News ES ({topic_query.strip()})", "url": f"https://news.google.com/rss/search?q={q}&hl=es-419&gl=MX&ceid=MX:es-419", "region": "LATAM"},
            ]
        else:
            feeds_to_query = FEEDS

        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
            for idx, feed in enumerate(feeds_to_query, 1):
                try:
                    if idx > 1 and "news.google.com/rss/search" in feed["url"]:
                        await asyncio.sleep(0.8)
                    resp = await client.get(feed["url"])
                    count = 0
                    if resp.status_code == 200:
                        root = ET.fromstring(resp.text)
                        for item in root.findall(".//item")[:max_items_per_feed]:
                            title = clean_html(item.findtext("title", ""))
                            desc = clean_html(item.findtext("description", ""))
                            link = item.findtext("link", "")
                            pub = item.findtext("pubDate", "")
                            if title and len(title) > 15:
                                all_items.append({
                                    "title": title,
                                    "snippet": desc[:250],
                                    "source": feed["name"],
                                    "region": feed["region"],
                                    "pubDate": pub,
                                    "link": link
                                })
                                count += 1
                        feed_logs.append(f"✅ {feed['name']}: {count} notícias")
                    else:
                        feed_logs.append(f"⚠️ {feed['name']}: HTTP {resp.status_code}")
                except Exception as e:
                    logger.warning(f"Error fetching feed {feed['name']}: {e}")
                    feed_logs.append(f"⚠️ {feed['name']}: erro ({type(e).__name__})")

                if on_progress:
                    await on_progress(
                        f"🔍 <b>[1/2] Coletando feeds ({idx}/{len(feeds_to_query)})...</b>\n"
                        + "\n".join(feed_logs)
                    )

            # Fallback to general science/tech feeds if targeted search yielded too few items
            if topic_query and len(all_items) < 6:
                for feed in FEEDS[:5]:
                    try:
                        resp = await client.get(feed["url"])
                        if resp.status_code == 200:
                            root = ET.fromstring(resp.text)
                            for item in root.findall(".//item")[:8]:
                                title = clean_html(item.findtext("title", ""))
                                desc = clean_html(item.findtext("description", ""))
                                link = item.findtext("link", "")
                                pub = item.findtext("pubDate", "")
                                if title and len(title) > 15:
                                    all_items.append({
                                        "title": title,
                                        "snippet": desc[:250],
                                        "source": feed["name"],
                                        "region": feed["region"],
                                        "pubDate": pub,
                                        "link": link
                                    })
                    except Exception:
                        pass

        if not all_items:
            raise RuntimeError("Não foi possível carregar as notícias em tempo real. Verifique a conexão.")
        return all_items

    async def get_yesterday_news_proposals(
        self,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
        excluded_titles: Optional[List[str]] = None,
        excluded_links: Optional[List[str]] = None,
        topic_query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fase 1: Investiga notícias recentes estritamente de Ciência, Tecnologia e Engenharia
        e retorna Título, Resumo e Estatísticas de Viralidade em Português, evitando temas já sugeridos.
        """
        news_items = await self.fetch_real_news(on_progress=on_progress, topic_query=topic_query)

        excluded_norm = [t.strip().lower() for t in (excluded_titles or []) if t and t.strip()]
        excluded_link_set = {u.strip() for u in (excluded_links or []) if u and u.strip()}
        seen_keys = set()
        filtered_items = []
        for item in news_items:
            t_low = item.get("title", "").strip().lower()
            link = (item.get("link") or "").strip()
            if not t_low or t_low in seen_keys:
                continue
            if link and link in excluded_link_set:
                continue
            # Filter out items whose title matches or strongly overlaps any previously rejected/shown title
            if any(ex in t_low or t_low in ex for ex in excluded_norm):
                continue
            seen_keys.add(t_low)
            filtered_items.append(item)

        pool = filtered_items if len(filtered_items) >= 6 else news_items
        # Round-robin interleave across feeds so every science/tech/engineering source is represented
        by_source: Dict[str, List[Dict[str, Any]]] = {}
        for item in pool:
            by_source.setdefault(item.get("source", "other"), []).append(item)
        interleaved: List[Dict[str, Any]] = []
        buckets = list(by_source.values())
        idx = 0
        while len(interleaved) < 60:
            added = False
            for b in buckets:
                if idx < len(b):
                    interleaved.append(b[idx])
                    added = True
                    if len(interleaved) >= 60:
                        break
            if not added:
                break
            idx += 1
        pool_slice = interleaved

        if on_progress:
            await on_progress(
                f"📰 <b>[2/2] {len(news_items)} notícias coletadas ({len(pool_slice)} inéditas analisadas)!</b>\n"
                f"🤖 Analisando com <code>{GEMINI_MODEL}</code> para selecionar 3 pautas inéditas com maior potencial viral...\n"
                f"<i>Isso leva ~20–35 segundos...</i>"
            )

        excluded_block = ""
        if excluded_norm:
            excluded_block = (
                "\nTEMAS JÁ SUGERIDOS ANTERIORMENTE (PROIBIDO REPETIR OU TRAZER VARIAÇÕES DESTES MESMOS ASSUNTOS):\n"
                + "\n".join(f"- {t}" for t in (excluded_titles or []))
                + "\n"
            )

        focus_block = ""
        if topic_query and topic_query.strip():
            focus_block = (
                f"\nFOCO TEMÁTICO OBRIGATÓRIO SOLICITADO PELO USUÁRIO: '{topic_query.strip()}'.\n"
                "As 3 pautas selecionadas DEVEM estar ligadas a esse tema específico sob a ótica de Ciência, Tecnologia ou Engenharia.\n"
                "IMPORTANTE: NUNCA retorne um array vazio []. Se o pool de RSS tiver poucas notícias exatas sobre o tema, use as notícias disponíveis que melhor conectem com o tema OU proponha 3 pautas científicas/tecnológicas reais e verificáveis sobre esse tema (deixando source_link vazio se não houver link direto no pool).\n"
            )

        prompt = f"""Você é o Curador Editorial de notícias para vídeos curtos explicativos (Reels/TikTok/Shorts) focados ESTRITAMENTE em Ciência, Tecnologia e Engenharia.
Abaixo estão notícias reais e recentes de feeds científicos e tecnológicos:

{json.dumps(pool_slice, indent=2, ensure_ascii=False)}
{excluded_block}{focus_block}
Sua tarefa nesta PRIMEIRA FASE:
1. Selecione 3 notícias INÉDITAS e DISTINTAS entre si que tratem ESTRITAMENTE de **Ciência, Tecnologia ou Engenharia** (descobertas científicas, física, espaço, IA, computação, semicondutores, robótica, energia/baterias, engenharia aeroespacial/civil/industrial, materiais ou biotecnologia) e que se beneficiem de uma explicação visual clara e didática.
2. PROIBIDO selecionar política partidária, eleições, guerras/geopolítica sem foco técnico, macroeconomia/tarifas, crimes, esportes, celebridades ou políticas administrativas de saúde pública (como regras de quem pode se vacinar).
3. NUNCA repita notícias ou assuntos listados na seção de temas já sugeridos anteriormente.
4. Para CADA uma, produza estritamente em PORTUGUÊS (Brasil):
   - "id": "topic_1", "topic_2", "topic_3"
   - "slug": slug curto em minúsculas (ex: "world-crise-energia")
   - "title": Título claro, direto e atraente da notícia em português
   - "summary": Resumo conciso dos fatos (2 a 3 frases no máximo)
   - "viral_stats": Métricas e dados objetivos de viralidade / repercussão (ex: "Destaque global na BBC/Reuters e alta busca sobre impacto econômico")
   - "source_link": Link original da notícia

NÃO inclua propostas de visual nem mecânicas de roteiro ainda. Apenas Título, Resumo e Estatísticas de Viralidade.
Retorne ESTRITAMENTE um JSON array com os 3 objetos."""

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
        )

        proposals = json.loads(res.text)
        if not isinstance(proposals, list) or len(proposals) == 0:
            raise ValueError("Não foi possível gerar as propostas editoriais.")

        # Resolve Google News redirect wrappers / shorteners to real publisher URLs
        resolved_urls = await asyncio.gather(
            *(resolve_real_url(p.get("source_link", "")) for p in proposals)
        )
        for p, final_url in zip(proposals, resolved_urls):
            orig = (p.get("source_link") or "").strip()
            if final_url and final_url != orig:
                p["raw_source_link"] = orig
                p["source_link"] = final_url

        return proposals

    def format_proposals_message(self, proposals: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Formata a mensagem em português com botões inline contendo APENAS o número.
        """
        date_str = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%d/%m/%Y")
        text = f"📰 <b>Pautas em Alta ({date_str})</b>\n"
        text += "<i>Ciência, Tecnologia e Engenharia:</i>\n\n"

        buttons_row = []
        for i, p in enumerate(proposals, 1):
            text += f"<b>[{i}] {p['title']}</b>\n"
            text += f"📝 <b>Resumo:</b> {p['summary']}\n"
            text += f"🔥 <b>Viralidade:</b> <i>{p.get('viral_stats', 'Alto engajamento')}</i>\n\n"

            # O botão contém APENAS o número
            buttons_row.append({"text": str(i), "callback_data": f"sel_topic:{p['id']}"})

        text += "👉 <i>Selecione o número do tema desejado abaixo, ou peça mais notícias:</i>"

        return {
            "text": text,
            "reply_markup": {
                "inline_keyboard": [
                    buttons_row,
                    [{"text": "🔄 Mais Notícias (Outras Pautas)", "callback_data": "cmd:more_news"}],
                ]
            }
        }
