
import re
import time
import html
import requests
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from urllib.parse import urljoin

BASE_URL = "https://news.livedoor.com"
CATEGORY_URL = "https://news.livedoor.com/topics/category/world/"
OUTPUT_FILE = "feed.xml"

MAX_PAGES = 10
MAX_ITEMS = 100

JST = timezone(timedelta(hours=9))

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
}

session = requests.Session()
session.headers.update(HEADERS)


def get_page(url):
    response = session.get(url, timeout=30)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    return BeautifulSoup(response.text, "html.parser")


def clean_text(value):
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(value))).strip()


def parse_date(text):
    match = re.search(
        r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日"
        r"(?:\s*(\d{1,2})時\s*(\d{1,2})分)?",
        text
    )

    if not match:
        return None

    year, month, day, hour, minute = match.groups()

    return datetime(
        int(year),
        int(month),
        int(day),
        int(hour or 0),
        int(minute or 0),
        tzinfo=JST
    )


def find_card(anchor):
    candidates = anchor.find_parents(
        ["li", "article", "div", "section"],
        limit=7
    )

    for node in candidates:
        links = node.find_all(
            "a",
            href=re.compile(r"/topics/detail/\d+")
        )

        if len(links) == 1:
            text = clean_text(node.get_text(" ", strip=True))
            if len(text) > 15:
                return node, text

    return anchor.parent, clean_text(
        anchor.parent.get_text(" ", strip=True)
    )


def extract_summary(card_text, title, date):
    text = card_text

    text = text.replace(title, "", 1)

    text = re.sub(
        r"20\d{2}年\s*\d{1,2}月\s*\d{1,2}日"
        r"(?:\s*\d{1,2}時\s*\d{1,2}分)?",
        "",
        text
    )

    text = clean_text(text)

    if len(text) >= 20:
        return text[:500]

    return ""


def get_article_details(url):
    try:
        soup = get_page(url)

        summary = ""

        # 优先使用网页自己的原生摘要
        for key in ["description", "og:description"]:
            meta = soup.find(
                "meta",
                attrs={"name": key}
            ) or soup.find(
                "meta",
                attrs={"property": key}
            )

            if meta:
                content = clean_text(meta.get("content", ""))
                if len(content) > 20:
                    summary = content
                    break

        # 尝试读取正文
        body_text = ""

        selectors = [
            ".articleBody",
            "#articleBody",
            ".article-body",
            ".articleBodyInner",
            "article"
        ]

        for selector in selectors:
            node = soup.select_one(selector)
            if node:
                candidate = clean_text(
                    node.get_text(" ", strip=True)
                )
                if len(candidate) > len(body_text):
                    body_text = candidate

        # 原生摘要不存在时，才根据正文内容整理
        if not summary and len(body_text) > 50:
            sentences = re.split(
                r"(?<=[。！？])\s*",
                body_text
            )

            sentences = [
                s.strip() for s in sentences
                if len(s.strip()) > 10
            ]

            summary = " ".join(sentences[:3])[:500]

        # 获取发布时间
        published = None

        time_node = soup.find("time")
        if time_node:
            published = parse_date(
                clean_text(time_node.get_text())
            )

            if not published:
                published = parse_date(
                    time_node.get("datetime", "")
                )

        if not published:
            published = parse_date(
                soup.get_text(" ", strip=True)[:1500]
            )

        return summary, published

    except Exception as e:
        print(f"读取文章详情失败：{url}，{e}")
        return "", None


def collect_news():
    news = []
    seen = set()

    for page in range(1, MAX_PAGES + 1):

        if page == 1:
            url = CATEGORY_URL
        else:
            url = f"{CATEGORY_URL}?p={page}"

        print(f"\n读取海外新闻第 {page} 页...")

        try:
            soup = get_page(url)
        except Exception as e:
            print(f"栏目页面读取失败：{e}")
            break

        anchors = soup.find_all(
            "a",
            href=re.compile(r"/topics/detail/\d+")
        )

        page_count = 0

        for anchor in anchors:

            href = anchor.get("href", "")
            article_url = urljoin(BASE_URL, href)

            match = re.search(
                r"/topics/detail/(\d+)",
                article_url
            )

            if not match:
                continue

            article_id = match.group(1)

            if article_id in seen:
                continue

            title = clean_text(
                anchor.get_text(" ", strip=True)
            )

            if not title or len(title) < 3:
                continue

            seen.add(article_id)

            card, card_text = find_card(anchor)

            summary = extract_summary(
                card_text, title, None
            )

            published = parse_date(card_text)

            # 原生摘要或时间缺失时读取详情页
            if not summary or not published:
                detail_summary, detail_date = (
                    get_article_details(article_url)
                )

                if not summary and detail_summary:
                    summary = detail_summary

                if not published and detail_date:
                    published = detail_date

            if not summary:
                summary = title

            if not published:
                published = datetime.now(JST)

            news.append({
                "id": article_id,
                "title": title,
                "link": article_url,
                "summary": summary,
                "published": published
            })

            page_count += 1

            if len(news) >= MAX_ITEMS:
                break

        print(f"本页找到 {page_count} 篇新闻")

        if len(news) >= MAX_ITEMS:
            break

        if page_count == 0:
            print("本页没有发现新文章，停止分页")
            break

        time.sleep(1)

    news.sort(
        key=lambda item: item["published"],
        reverse=True
    )

    return news[:MAX_ITEMS]


def create_rss(news):

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(
        channel, "title"
    ).text = "livedoor News - World"

    ET.SubElement(
        channel, "link"
    ).text = CATEGORY_URL

    ET.SubElement(
        channel, "description"
    ).text = "livedoor 日本海外新闻栏目"

    ET.SubElement(
        channel, "language"
    ).text = "ja"

    ET.SubElement(
        channel, "lastBuildDate"
    ).text = format_datetime(datetime.now(timezone.utc))

    for item in news:

        entry = ET.SubElement(channel, "item")

        ET.SubElement(
            entry, "title"
        ).text = item["title"]

        ET.SubElement(
            entry, "link"
        ).text = item["link"]

        ET.SubElement(
            entry, "guid", isPermaLink="false"
        ).text = item["id"]

        ET.SubElement(
            entry, "description"
        ).text = item["summary"]

        ET.SubElement(
            entry, "pubDate"
        ).text = format_datetime(
            item["published"].astimezone(timezone.utc)
        )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")

    tree.write(
        OUTPUT_FILE,
        encoding="utf-8",
        xml_declaration=True
    )

    print(f"\nRSS生成成功，共 {len(news)} 篇新闻")


def main():
    print("=" * 55)
    print("开始生成 livedoor 海外新闻 RSS")
    print("=" * 55)

    news = collect_news()

    if not news:
        raise RuntimeError(
            "没有获取到海外新闻，请检查栏目页面或网站访问状态"
        )

    print("\n新闻样本：")

    for item in news[:5]:
        print("标题：", item["title"])
        print("摘要：", item["summary"][:100])
        print("链接：", item["link"])
        print("-" * 40)

    create_rss(news)


if __name__ == "__main__":
    main()
