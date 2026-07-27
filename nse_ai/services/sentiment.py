"""
News Sentiment Service
Fetches live financial news for NSE stocks, runs FinBERT sentiment analysis,
returns scored headlines + an aggregate sentiment score.
"""

import asyncio
import re
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
import httpx
import feedparser


@dataclass
class NewsItem:
    title: str
    source: str
    url: str
    published: str
    sentiment: str      # POSITIVE | NEGATIVE | NEUTRAL
    sentiment_score: float   # -1.0 to +1.0
    confidence: float   # 0–1


@dataclass
class SentimentResult:
    symbol: str
    overall_score: float        # -1.0 to +1.0
    overall_label: str          # BULLISH | BEARISH | NEUTRAL
    news_count: int
    positive_count: int
    negative_count: int
    neutral_count: int
    articles: list[NewsItem]
    model_used: str


# RSS feeds for Indian financial news
NEWS_FEEDS = [
    ('Economic Times Markets',    'https://economictimes.indiatimes.com/markets/rss.cms'),
    ('Moneycontrol',              'https://www.moneycontrol.com/rss/MCtopnews.xml'),
    ('Business Standard Markets', 'https://www.business-standard.com/rss/markets-106.rss'),
    ('LiveMint Markets',          'https://www.livemint.com/rss/markets'),
    ('NDTV Profit',               'https://feeds.feedburner.com/ndtvprofit-latest'),
]


class SentimentService:
    def __init__(self):
        self._pipeline = None
        self._model_name = 'ProsusAI/finbert'
        self._loaded = False
        self._news_cache: dict[str, list] = {}

    def _load_model(self):
        """Lazy-load FinBERT — only downloads on first call (~400MB)."""
        if self._loaded:
            return
        try:
            from transformers import pipeline, AutoTokenizer, AutoModelForSequenceClassification
            print('[Sentiment] Loading FinBERT model...')
            tokenizer = AutoTokenizer.from_pretrained(self._model_name)
            model = AutoModelForSequenceClassification.from_pretrained(self._model_name)
            self._pipeline = pipeline(
                'text-classification',
                model=model,
                tokenizer=tokenizer,
                device=-1,          # CPU; change to 0 for GPU
                max_length=512,
                truncation=True,
            )
            self._loaded = True
            print('[Sentiment] ✅ FinBERT loaded')
        except Exception as e:
            print(f'[Sentiment] FinBERT unavailable ({e}), using lexicon fallback')
            self._pipeline = None
            self._loaded = True

    # ── Main entry ────────────────────────────────────────────────────────────

    async def analyse(self, symbol: str, company_name: str = '') -> SentimentResult:
        self._load_model()

        # Fetch news
        articles_raw = await self._fetch_news(symbol, company_name)

        if not articles_raw:
            return SentimentResult(
                symbol=symbol, overall_score=0.0, overall_label='NEUTRAL',
                news_count=0, positive_count=0, negative_count=0, neutral_count=0,
                articles=[], model_used='none',
            )

        # Score each article
        scored = self._score_articles(articles_raw)

        # Aggregate
        scores = [a.sentiment_score for a in scored]
        avg = sum(scores) / len(scores) if scores else 0
        pos = sum(1 for s in scores if s > 0.15)
        neg = sum(1 for s in scores if s < -0.15)
        neu = len(scores) - pos - neg

        label = 'BULLISH' if avg > 0.1 else 'BEARISH' if avg < -0.1 else 'NEUTRAL'
        model = 'finbert' if self._pipeline else 'lexicon'

        return SentimentResult(
            symbol=symbol,
            overall_score=round(avg, 3),
            overall_label=label,
            news_count=len(scored),
            positive_count=pos,
            negative_count=neg,
            neutral_count=neu,
            articles=scored[:10],   # top 10
            model_used=model,
        )

    # ── News Fetching ─────────────────────────────────────────────────────────

    async def _fetch_news(self, symbol: str,
                          company_name: str) -> list[dict]:
        """Fetch from RSS feeds, filter relevant articles."""
        tasks = [self._fetch_feed(name, url) for name, url in NEWS_FEEDS]
        all_feeds = await asyncio.gather(*tasks, return_exceptions=True)

        articles = []
        search_terms = [symbol.upper()]
        if company_name:
            # Add key words from company name
            words = [w for w in company_name.split() if len(w) > 3]
            search_terms.extend(words[:3])

        for feed_result in all_feeds:
            if isinstance(feed_result, Exception):
                continue
            for item in feed_result:
                text = (item.get('title', '') + ' ' + item.get('summary', '')).upper()
                if any(term in text for term in search_terms):
                    articles.append(item)

        # If no symbol-specific news, take general market news
        if len(articles) < 3:
            for feed_result in all_feeds:
                if isinstance(feed_result, list):
                    articles.extend(feed_result[:3])

        # Deduplicate by title hash
        seen = set()
        unique = []
        for a in articles:
            h = hashlib.md5(a.get('title', '').encode()).hexdigest()
            if h not in seen:
                seen.add(h)
                unique.append(a)

        return unique[:20]

    async def _fetch_feed(self, source: str, url: str) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                resp = await client.get(url, headers={
                    'User-Agent': 'Mozilla/5.0 (compatible; NSEMarkets/1.0)'
                })
                feed = feedparser.parse(resp.text)
                items = []
                for entry in feed.entries[:15]:
                    items.append({
                        'title':     entry.get('title', ''),
                        'summary':   entry.get('summary', ''),
                        'url':       entry.get('link', ''),
                        'published': entry.get('published', datetime.now(timezone.utc).isoformat()),
                        'source':    source,
                    })
                return items
        except Exception:
            return []

    # ── Scoring ───────────────────────────────────────────────────────────────

    def _score_articles(self, articles: list[dict]) -> list[NewsItem]:
        texts = [a['title'] + '. ' + a.get('summary', '')[:200] for a in articles]

        if self._pipeline:
            scores = self._finbert_score(texts)
        else:
            scores = [self._lexicon_score(t) for t in texts]

        result = []
        for article, (label, conf, raw_score) in zip(articles, scores):
            result.append(NewsItem(
                title=article['title'][:200],
                source=article['source'],
                url=article['url'],
                published=self._fmt_time(article.get('published', '')),
                sentiment=label,
                sentiment_score=round(raw_score, 3),
                confidence=round(conf, 3),
            ))

        # Sort: most negative first (actionable), then positive
        result.sort(key=lambda x: abs(x.sentiment_score), reverse=True)
        return result

    def _finbert_score(self, texts: list[str]) -> list[tuple]:
        """Run FinBERT on a batch of texts."""
        results = []
        try:
            batch_results = self._pipeline(texts, batch_size=8)
            for res in batch_results:
                label_map = {'positive': 1.0, 'negative': -1.0, 'neutral': 0.0}
                label = res['label'].lower()
                score = label_map.get(label, 0.0) * res['score']
                display = label.upper()
                results.append((display, res['score'], score))
        except Exception as e:
            print(f'[Sentiment] FinBERT inference error: {e}')
            results = [self._lexicon_score(t) for t in texts]
        return results

    def _lexicon_score(self, text: str) -> tuple:
        """Financial lexicon fallback — no model needed."""
        text_lower = text.lower()

        positive_words = [
            'surge', 'rally', 'gain', 'profit', 'growth', 'beat', 'strong',
            'record', 'high', 'buy', 'upgrade', 'outperform', 'bullish',
            'positive', 'rise', 'soar', 'jump', 'boost', 'revenue', 'dividend',
            'expand', 'recovery', 'upside', 'breakout', 'momentum', 'target',
        ]
        negative_words = [
            'fall', 'drop', 'loss', 'decline', 'weak', 'miss', 'cut', 'sell',
            'downgrade', 'underperform', 'bearish', 'negative', 'crash', 'plunge',
            'slump', 'risk', 'concern', 'warning', 'caution', 'slowdown', 'debt',
            'fraud', 'penalty', 'lawsuit', 'probe', 'investigation',
        ]

        pos_count = sum(1 for w in positive_words if w in text_lower)
        neg_count = sum(1 for w in negative_words if w in text_lower)
        total = pos_count + neg_count

        if total == 0:
            return ('NEUTRAL', 0.5, 0.0)

        raw = (pos_count - neg_count) / total
        label = 'POSITIVE' if raw > 0.1 else 'NEGATIVE' if raw < -0.1 else 'NEUTRAL'
        conf = min(0.9, 0.5 + abs(raw) * 0.5)
        return (label, conf, raw)

    def _fmt_time(self, published: str) -> str:
        try:
            from dateutil import parser as dp
            dt = dp.parse(published)
            now = datetime.now(timezone.utc)
            diff = now - dt.replace(tzinfo=timezone.utc)
            hours = int(diff.total_seconds() / 3600)
            if hours < 1:   return 'Just now'
            if hours < 24:  return f'{hours}h ago'
            days = hours // 24
            return f'{days}d ago'
        except Exception:
            return 'Recently'
