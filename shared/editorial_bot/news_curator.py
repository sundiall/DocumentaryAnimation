import asyncio
import datetime
import html
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Awaitable, Callable, Dict, List, Optional
import httpx
from google import genai
from google.genai import types

from .config import GEMINI_MODEL

logger = logging.getLogger("news_curator")

# Authoritative feeds covering Brazil and Major World Events (Geopolitics, Economy, Science, Tech, Health)
FEEDS = [
    {
        "name": "Google Notícias Brasil (Mundo)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx1YlY4U0FtVnVHZ0pMVWlnQVAB?hl=pt-BR&gl=BR&ceid=BR:pt-419",
        "region": "Brasil/Mundo"
    },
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
        "name": "Google Notícias Brasil (Economia)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx6TVdZU0FtVnVHZ0pMVWlnQVAB?hl=pt-BR&gl=BR&ceid=BR:pt-419",
        "region": "Brasil/Mundo"
    },
    {
        "name": "BBC Brasil",
        "url": "https://feeds.bbci.co.uk/portuguese/rss.xml",
        "region": "Brasil/Mundo"
    },
    {
        "name": "BBC News (World)",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "region": "Global"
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
        "name": "Google News (World)",
        "url": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx1YlY4U0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
        "region": "Global"
    },
    {
        "name": "The Guardian (World)",
        "url": "https://www.theguardian.com/world/rss",
        "region": "Global"
    },
    {
        "name": "NPR News (World & Science)",
        "url": "https://feeds.npr.org/1004/rss.xml",
        "region": "Global"
    }
]

def clean_html(raw_html: str) -> str:
    cleantext = re.sub(r'<.*?>', '', raw_html or '')
    return html.unescape(cleantext).strip()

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
    ) -> List[Dict[str, Any]]:
        all_items = []
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        feed_logs = []
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
            for idx, feed in enumerate(FEEDS, 1):
                try:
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
                except Exception as e:
                    logger.warning(f"Error fetching feed {feed['name']}: {e}")
                    feed_logs.append(f"⚠️ {feed['name']}: erro ({type(e).__name__})")

                if on_progress:
                    await on_progress(
                        f"🔍 <b>[1/2] Coletando feeds ({idx}/{len(FEEDS)})...</b>\n"
                        + "\n".join(feed_logs)
                    )

        if not all_items:
            raise RuntimeError("Não foi possível carregar as notícias em tempo real. Verifique a conexão.")
        return all_items

    async def get_yesterday_news_proposals(
        self,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
        excluded_titles: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fase 1: Investiga notícias recentes (Brasil e principais eventos mundiais) e retorna
        apenas Título, Resumo e Estatísticas de Viralidade em Português, evitando temas já sugeridos.
        """
        news_items = await self.fetch_real_news(on_progress=on_progress)

        excluded_norm = [t.strip().lower() for t in (excluded_titles or []) if t and t.strip()]
        seen_keys = set()
        filtered_items = []
        for item in news_items:
            t_low = item.get("title", "").strip().lower()
            if not t_low or t_low in seen_keys:
                continue
            # Filter out items whose title matches or strongly overlaps any previously rejected/shown title
            if any(ex in t_low or t_low in ex for ex in excluded_norm):
                continue
            seen_keys.add(t_low)
            filtered_items.append(item)

        pool = filtered_items if len(filtered_items) >= 6 else news_items
        # Interleave feeds/regions so Gemini sees diverse world + Brazil + science/tech stories
        pool_slice = pool[:50]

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

        prompt = f"""Você é o Curador Editorial de notícias para vídeos curtos explicativos (Reels/TikTok/Shorts).
Abaixo estão notícias reais e recentes cobrindo os principais eventos mundiais, geopolítica, economia, ciência, tecnologia, saúde e Brasil:

{json.dumps(pool_slice, indent=2, ensure_ascii=False)}
{excluded_block}
Sua tarefa nesta PRIMEIRA FASE:
1. Selecione 3 notícias INÉDITAS e DISTINTAS entre si com maior potencial de engajamento que se beneficiam de uma explicação clara e didática (incluindo grandes eventos mundiais, tecnologia, ciência, economia ou saúde).
2. NUNCA repita notícias ou assuntos listados na seção de temas já sugeridos anteriormente.
3. Para CADA uma, produza estritamente em PORTUGUÊS (Brasil):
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

        return proposals

    def format_proposals_message(self, proposals: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Formata a mensagem em português com botões inline contendo APENAS o número.
        """
        date_str = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%d/%m/%Y")
        text = f"📰 <b>Pautas em Alta ({date_str})</b>\n"
        text += "<i>Principais eventos mundiais, ciência, tecnologia, economia e saúde:</i>\n\n"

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
