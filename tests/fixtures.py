"""Shared fixtures for tests."""

from __future__ import annotations

import base64
import io

from PIL import Image

from productvid.models import BestsellerEntry, Product


def bestsellers_html() -> str:
    """A trimmed-down Amazon Best Sellers page mirroring the live markup."""
    cards = []
    for i in range(1, 4):
        cards.append(
            f"""
            <div id="gridItemRoot" class="zg-grid-general-faceout">
              <div class="p13n-sc-uncoverable-faceout">
                <span class="zg-bdg-text">#{i}</span>
                <a class="a-link-normal" href="/Apple-AirPods/dp/B0{i}ABCDE01/ref=zg_bs_g_electronics_d_sccl_{i}">
                  <img alt="Product {i} wireless earbuds" src="https://m.media-amazon.com/images/I/img{i}._AC_UL320_.jpg"/>
                </a>
                <div>
                  <span class="a-icon-star-small"><span aria-label="4.{i} out of 5 stars">4.{i} out of 5 stars</span></span>
                  <span class="a-size-small">1,2{i}3 ratings</span>
                </div>
                <span class="_cDEzb_p13n-sc-price_3mJ9Z">$12{i}.99</span>
              </div>
            </div>
            """
        )
    return f"""<!doctype html><html><body>
      {''.join(cards)}
      <div id="gridItemRoot">
        <div class="zg-grid-general-faceout"><a href="/dp/B01ABCDE01">dupe should be dropped</a></div>
      </div>
    </body></html>"""


def product_html() -> str:
    return """<!doctype html><html><head>
      <script type="application/ld+json">
      {"@context":"https://schema.org","@type":"Product","name":"Widget",
       "image":["https://m.media-amazon.com/images/I/ldimg._AC_SL1000_.jpg"],
       "aggregateRating":{"ratingValue":"4.6","reviewCount":"1200"}}
      </script>
    </head><body>
      <span id="productTitle">  Widget  Pro  Wireless   Earbuds  </span>
      <a id="bylineInfo">Visit the Widget Store</a>
      <div id="feature-bullets">
        <ul>
          <li><span class="a-list-item">Active noise cancelling with 40 hours of battery life</span></li>
          <li><span class="a-list-item">IPX7 waterproof and sweat resistant build</span></li>
          <li><span class="a-list-item">Short</span></li>
        </ul>
      </div>
      <div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">$59.99</span></span></div>
      <span id="acrPopover" title="4.6 out of 5 stars"></span>
      <span id="acrCustomerReviewText">1,200 ratings</span>
      <div id="landingImage" data-old-hires="https://m.media-amazon.com/images/I/main._SL1500_.jpg"></div>
      <div id="altImages">
        <img src="https://m.media-amazon.com/images/I/alt1._AC_US200_.jpg"/>
        <img src="https://m.media-amazon.com/images/I/main._SL1500_.jpg"/>
        <img src="https://m.media-amazon.com/images/I/sprite.png"/>
      </div>
      <div id="aplus"><img data-src="https://m.media-amazon.com/images/I/aplus1._SL1200_.jpg"/></div>
    </body></html>"""


def png_bytes(width: int = 800, height: int = 600, color=(200, 40, 60)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def sample_product() -> Product:
    return Product(
        asin="B0TEST12345",
        title="Acme Ultra Wireless Earbuds with Active Noise Cancellation, 40-Hour Battery, IPX7 Waterproof, Bluetooth 5.3 for Running and Gaming",
        url="https://www.amazon.com/dp/B0TEST12345",
        category="electronics",
        rank=3,
        price="$59.99",
        rating=4.6,
        review_count=15230,
        brand="Acme",
        features=[
            "Active noise cancelling with 40 hours of battery life",
            "IPX7 waterproof and sweat resistant build",
        ],
        image_urls=["https://m.media-amazon.com/images/I/a._AC_SL1500_.jpg"],
    )


def sample_entry() -> BestsellerEntry:
    return BestsellerEntry(rank=3, asin="B0TEST12345", title="Acme Earbuds", url="https://www.amazon.com/dp/B0TEST12345", price="$59.99", rating=4.6, review_count=15230)
