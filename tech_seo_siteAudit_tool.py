import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse, urljoin
import ssl
import socket
import datetime
import re
import json
from pathlib import Path
import time
import warnings
import os
warnings.filterwarnings("ignore")

# Try to import Playwright for JavaScript rendering
try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

class SiteAuditor:
    def __init__(self, url):
        self.url = url
        self.results = {
            'url': url,
            'redirects': [],
            'final_url': None,
            'status_code': None,
            'url_variants': {},
            'js_rendering': {
                'with_js': None,
                'without_js': None,
                'content_difference': 0,
                'missing_elements': [],
                'recommendation': None,
                'explanation': {
                    'csr': '',
                    'ssr': '',
                    'isr': ''
                }
            },
            'robots_txt': {
                'exists': False,
                'content': None,
                'disallows': [],
                'allows': []
            },
            'sitemap_xml': {
                'exists': False,
                'content': None,
                'urls': []
            },
            'ssl': {
                'issuer': None,
                'expiry': None,
                'tls_version': None,
                'valid': False
            },
            'performance': {
                'lighthouse_desktop': None,
                'lighthouse_mobile': None,
                'core_web_vitals': {}
            },
            'on_page': {
                'title': None,
                'meta_description': None,
                'headings': [],
                'structured_data': []
            },
            'images': {
                'total': 0,
                'missing_alt': 0,
                'large_images': [],
                'mixed_content': []
            },
            'mobile': {
                'viewport': False,
                'touch_elements': False,
                'font_sizes': []
            },
            'crawlability': {
                'broken_links': [],
                'robots_meta': [],
                'sitemap_coverage': 0
            },
            'analytics': {
                'ga': False,
                'gtm': False,
                'gsc': False
            },
            'backlinks': {
                'total': 0,
                'referring_domains': 0,
                'toxic_links': 0
            },
            'audit_date': datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })

    def check_url_variants(self):
        """Check all variants (www/non-www, http/https) and show redirect chain."""
        base_url = self.url.replace("http://", "").replace("https://", "").strip("/")
        
        variants = [
            f"http://{base_url}",
            f"https://{base_url}",
            f"http://www.{base_url}",
            f"https://www.{base_url}",
        ]
        
        for url in variants:
            try:
                r = self.session.head(url, allow_redirects=True, timeout=5)
                if r.status_code >= 400:
                    r = self.session.get(url, allow_redirects=True, timeout=5)
                
                # build redirect chain
                redirect_chain = []
                for prev in r.history:
                    loc = prev.headers.get("Location", "")
                    redirect_chain.append(f"{prev.status_code} -> {loc}")
                
                self.results['url_variants'][url] = {
                    "status": r.status_code,
                    "final_url": r.url,
                    "redirect_chain": redirect_chain,
                    "ok": r.ok
                }
            except requests.exceptions.RequestException as e:
                self.results['url_variants'][url] = {"error": str(e)}

    def check_js_rendering(self):
        """Compare page rendering with and without JavaScript"""
        if not PLAYWRIGHT_AVAILABLE:
            self.results['js_rendering']['recommendation'] = "Playwright not available. Install playwright package for JS rendering analysis."
            self.results['js_rendering']['explanation'] = {
                'csr': 'Client-Side Rendering: Page content is rendered by JavaScript in the browser.',
                'ssr': 'Server-Side Rendering: Page content is rendered on the server before sending to browser.',
                'isr': 'Incremental Static Regeneration: Pages are pre-rendered and updated periodically.'
            }
            return
        
        # Get page without JavaScript (using requests)
        try:
            response_no_js = self.session.get(self.url, timeout=10)
            soup_no_js = BeautifulSoup(response_no_js.text, 'html.parser')
            self.results['js_rendering']['without_js'] = {
                'title': soup_no_js.find('title').text if soup_no_js.find('title') else None,
                'headings': [h.text.strip() for h in soup_no_js.find_all(['h1', 'h2', 'h3'])],
                'paragraphs': [p.text.strip() for p in soup_no_js.find_all('p')],
                'content_length': len(response_no_js.text)
            }
        except Exception as e:
            self.results['js_rendering']['without_js'] = {'error': str(e)}
            return
        
        # Get page with JavaScript (using Playwright)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(self.url, timeout=10000)
                
                # Wait for page to load
                page.wait_for_load_state('networkidle', timeout=10000)
                
                # Get page content
                content = page.content()
                soup_with_js = BeautifulSoup(content, 'html.parser')
                
                self.results['js_rendering']['with_js'] = {
                    'title': soup_with_js.find('title').text if soup_with_js.find('title') else None,
                    'headings': [h.text.strip() for h in soup_with_js.find_all(['h1', 'h2', 'h3'])],
                    'paragraphs': [p.text.strip() for p in soup_with_js.find_all('p')],
                    'content_length': len(content)
                }
                
                browser.close()
        except Exception as e:
            self.results['js_rendering']['with_js'] = {'error': str(e)}
            return
        
        # Compare the two versions
        self.compare_js_rendering()

    def compare_js_rendering(self):
        """Compare JS and non-JS rendered content"""
        without_js = self.results['js_rendering']['without_js']
        with_js = self.results['js_rendering']['with_js']
        
        if 'error' in without_js or 'error' in with_js:
            return
        
        # Calculate content difference
        content_diff = 0
        if with_js['content_length'] > 0:
            content_diff = ((with_js['content_length'] - without_js['content_length']) / with_js['content_length']) * 100
        self.results['js_rendering']['content_difference'] = round(content_diff, 2)
        
        # Check for missing elements
        missing_elements = []
        
        # Check title
        if without_js['title'] != with_js['title']:
            missing_elements.append("Title tag differs or missing without JS")
        
        # Check headings
        if len(without_js['headings']) < len(with_js['headings']):
            missing_count = len(with_js['headings']) - len(without_js['headings'])
            missing_elements.append(f"{missing_count} headings missing without JS")
        
        # Check paragraphs
        if len(without_js['paragraphs']) < len(with_js['paragraphs']):
            missing_count = len(with_js['paragraphs']) - len(without_js['paragraphs'])
            missing_elements.append(f"{missing_count} paragraphs missing without JS")
        
        self.results['js_rendering']['missing_elements'] = missing_elements
        
        # Generate recommendation
        if content_diff > 50 or len(missing_elements) > 2:
            self.results['js_rendering']['recommendation'] = "HIGH PRIORITY: Implement SSR or ISR"
        elif content_diff > 20 or len(missing_elements) > 0:
            self.results['js_rendering']['recommendation'] = "MEDIUM PRIORITY: Consider SSR or ISR"
        else:
            self.results['js_rendering']['recommendation'] = "LOW PRIORITY: Current rendering is acceptable"
        
        # Add explanations
        self.results['js_rendering']['explanation'] = {
            'csr': 'Client-Side Rendering (CSR): Content is rendered in the browser using JavaScript. Search engines may struggle to index content properly.',
            'ssr': 'Server-Side Rendering (SSR): Content is rendered on the server before sending to the browser. Ensures search engines can crawl all content.',
            'isr': 'Incremental Static Regeneration (ISR): Pages are pre-rendered at build time and regenerated periodically. Balances performance and freshness.'
        }

    def check_redirects(self):
        """Check for redirects and redirect chains"""
        try:
            response = self.session.get(self.url, allow_redirects=True, timeout=10)
            self.results['status_code'] = response.status_code
            self.results['final_url'] = response.url
            
            # Get redirect history
            if len(response.history) > 0:
                for resp in response.history:
                    self.results['redirects'].append({
                        'url': resp.url,
                        'status_code': resp.status_code
                    })
        except Exception as e:
            self.results['status_code'] = f"Error: {str(e)}"
            self.results['final_url'] = self.url

    def check_robots_txt(self):
        """Check robots.txt file"""
        robots_url = urljoin(self.url, '/robots.txt')
        try:
            response = self.session.get(robots_url, timeout=10)
            if response.status_code == 200:
                self.results['robots_txt']['exists'] = True
                self.results['robots_txt']['content'] = response.text
                
                # Parse robots.txt
                lines = response.text.split('\n')
                for line in lines:
                    line = line.strip().lower()
                    if line.startswith('disallow:'):
                        path = line.split(':', 1)[1].strip()
                        if path:
                            self.results['robots_txt']['disallows'].append(path)
                    elif line.startswith('allow:'):
                        path = line.split(':', 1)[1].strip()
                        if path:
                            self.results['robots_txt']['allows'].append(path)
        except Exception as e:
            self.results['robots_txt']['exists'] = False
            self.results['robots_txt']['content'] = f"Error: {str(e)}"

    def check_sitemap_xml(self):
        """Check sitemap.xml file"""
        sitemap_url = urljoin(self.url, '/sitemap.xml')
        try:
            response = self.session.get(sitemap_url, timeout=10)
            if response.status_code == 200:
                self.results['sitemap_xml']['exists'] = True
                self.results['sitemap_xml']['content'] = response.text
                
                # Parse sitemap.xml
                soup = BeautifulSoup(response.text, 'xml')
                urls = soup.find_all('url')
                for url in urls:
                    loc = url.find('loc')
                    if loc:
                        self.results['sitemap_xml']['urls'].append(loc.text)
        except Exception as e:
            self.results['sitemap_xml']['exists'] = False
            self.results['sitemap_xml']['content'] = f"Error: {str(e)}"

    def check_ssl(self):
        """Check SSL certificate details"""
        try:
            parsed_url = urlparse(self.url)
            hostname = parsed_url.netloc
            port = 443
            
            context = ssl.create_default_context()
            with socket.create_connection((hostname, port), timeout=10) as sock:
                with context.wrap_socket(sock, server_hostname=hostname) as ssock:
                    cert = ssock.getpeercert()
                    
                    # Get issuer
                    issuer = dict(x[0] for x in cert['issuer'])
                    self.results['ssl']['issuer'] = issuer.get('organizationName', 'Unknown')
                    
                    # Get expiry date
                    expiry_date = datetime.datetime.strptime(cert['notAfter'], '%b %d %H:%M:%S %Y %Z')
                    self.results['ssl']['expiry'] = expiry_date.strftime('%Y-%m-%d')
                    
                    # Get TLS version
                    self.results['ssl']['tls_version'] = ssock.version()
                    self.results['ssl']['valid'] = True
        except Exception as e:
            self.results['ssl']['valid'] = False
            self.results['ssl']['issuer'] = f"Error: {str(e)}"

    def check_on_page_seo(self):
        """Check on-page SEO elements"""
        try:
            response = self.session.get(self.results['final_url'] or self.url, timeout=10)
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Check title
            title_tag = soup.find('title')
            if title_tag:
                self.results['on_page']['title'] = title_tag.text.strip()
            
            # Check meta description
            meta_desc = soup.find('meta', attrs={'name': 'description'})
            if meta_desc:
                self.results['on_page']['meta_description'] = meta_desc.get('content', '').strip()
            
            # Check headings
            for i in range(1, 7):
                headings = soup.find_all(f'h{i}')
                for heading in headings:
                    self.results['on_page']['headings'].append({
                        'level': i,
                        'text': heading.text.strip()
                    })
            
            # Check structured data
            scripts = soup.find_all('script', type='application/ld+json')
            for script in scripts:
                try:
                    data = json.loads(script.string)
                    self.results['on_page']['structured_data'].append(data)
                except:
                    pass
        except Exception as e:
            self.results['on_page']['title'] = f"Error: {str(e)}"

    def check_images(self):
        """Check images for alt attributes and mixed content"""
        try:
            response = self.session.get(self.results['final_url'] or self.url, timeout=10)
            soup = BeautifulSoup(response.text, 'html.parser')
            images = soup.find_all('img')
            
            for img in images:
                self.results['images']['total'] += 1
                
                # Check alt attribute
                if not img.get('alt'):
                    self.results['images']['missing_alt'] += 1
                
                # Check image size
                src = img.get('src')
                if src and not src.startswith('data:'):
                    try:
                        img_url = urljoin(self.url, src)
                        img_response = self.session.head(img_url, timeout=5)
                        if 'Content-Length' in img_response.headers:
                            size = int(img_response.headers['Content-Length'])
                            if size > 200 * 1024:  # 200KB
                                self.results['images']['large_images'].append({
                                    'url': img_url,
                                    'size': size
                                })
                    except:
                        pass
                
                # Check mixed content
                if src and src.startswith('http://') and self.url.startswith('https://'):
                    self.results['images']['mixed_content'].append(src)
        except Exception as e:
            self.results['images']['total'] = f"Error: {str(e)}"

    def check_mobile(self):
        """Check mobile-friendliness"""
        try:
            response = self.session.get(self.results['final_url'] or self.url, timeout=10)
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Check viewport meta tag
            viewport = soup.find('meta', attrs={'name': 'viewport'})
            if viewport:
                self.results['mobile']['viewport'] = True
            
            # Check for touch elements (simplified)
            buttons = soup.find_all('button')
            links = soup.find_all('a')
            self.results['mobile']['touch_elements'] = len(buttons) > 0 or len(links) > 0
            
            # Check font sizes (simplified)
            style_tags = soup.find_all('style')
            for style in style_tags:
                if style.string:
                    font_sizes = re.findall(r'font-size:\s*(\d+)px', style.string)
                    for size in font_sizes:
                        self.results['mobile']['font_sizes'].append(int(size))
        except Exception as e:
            self.results['mobile']['viewport'] = f"Error: {str(e)}"

    def check_crawlability(self):
        """Check crawlability and indexing"""
        try:
            response = self.session.get(self.results['final_url'] or self.url, timeout=10)
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Check robots meta tags
            meta_robots = soup.find('meta', attrs={'name': 'robots'})
            if meta_robots:
                content = meta_robots.get('content', '').lower()
                if 'noindex' in content or 'nofollow' in content:
                    self.results['crawlability']['robots_meta'].append({
                        'url': self.url,
                        'content': content
                    })
            
            # Check for broken links (limited to first 10 links)
            links = soup.find_all('a', href=True)[:10]
            for link in links:
                href = link.get('href')
                if href and not href.startswith('#') and not href.startswith('javascript:'):
                    try:
                        link_url = urljoin(self.url, href)
                        link_response = self.session.head(link_url, timeout=5)
                        if link_response.status_code >= 400:
                            self.results['crawlability']['broken_links'].append({
                                'url': link_url,
                                'status_code': link_response.status_code
                            })
                    except:
                        self.results['crawlability']['broken_links'].append({
                            'url': href,
                            'status_code': 'Error'
                        })
            
            # Calculate sitemap coverage (simplified)
            if self.results['sitemap_xml']['exists'] and self.results['sitemap_xml']['urls']:
                total_urls = len(self.results['sitemap_xml']['urls'])
                checked_urls = min(5, total_urls)  # Check only first 5 URLs to avoid timeout
                accessible_urls = 0
                
                for url in self.results['sitemap_xml']['urls'][:checked_urls]:
                    try:
                        url_response = self.session.head(url, timeout=5)
                        if url_response.status_code < 400:
                            accessible_urls += 1
                    except:
                        pass
                
                self.results['crawlability']['sitemap_coverage'] = int((accessible_urls / checked_urls) * 100) if checked_urls > 0 else 0
        except Exception as e:
            self.results['crawlability']['broken_links'] = f"Error: {str(e)}"

    def check_analytics(self):
        """Check for analytics and tracking codes"""
        try:
            response = self.session.get(self.results['final_url'] or self.url, timeout=10)
            content = response.text.lower()
            
            # Check Google Analytics
            if 'google-analytics.com' in content or 'gtag(' in content or 'ga(' in content:
                self.results['analytics']['ga'] = True
            
            # Check Google Tag Manager
            if 'googletagmanager.com' in content or 'gtm.start' in content:
                self.results['analytics']['gtm'] = True
            
            # Check Google Search Console verification
            if 'google-site-verification' in content:
                self.results['analytics']['gsc'] = True
        except Exception as e:
            pass

    def audit(self):
        """Run the complete audit"""
        print(f"Auditing {self.url}...")
        self.check_url_variants()
        self.check_redirects()
        self.check_robots_txt()
        self.check_sitemap_xml()
        self.check_ssl()
        self.check_js_rendering()  # Added JS rendering check
        self.check_on_page_seo()
        self.check_images()
        self.check_mobile()
        self.check_crawlability()
        self.check_analytics()
        print("Audit completed!")
        return self.results

    def generate_html_report(self):
        """Generate HTML report from audit results"""
        html_template = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Technical SEO Audit Report - {url}</title>
    <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 1200px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
        }}
        .container {{
            background: white;
            padding: 30px;
            border-radius: 10px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        h1 {{
            color: #2c3e50;
            text-align: center;
            border-bottom: 3px solid #3498db;
            padding-bottom: 10px;
        }}
        h2 {{
            color: #34495e;
            border-left: 4px solid #3498db;
            padding-left: 15px;
            margin-top: 30px;
        }}
        h3 {{
            color: #2c3e50;
            margin-top: 20px;
        }}
        .critical {{
            background-color: #ffebee;
            border-left: 4px solid #f44336;
            padding: 15px;
            margin: 10px 0;
            border-radius: 5px;
        }}
        .warning {{
            background-color: #fff3e0;
            border-left: 4px solid #ff9800;
            padding: 15px;
            margin: 10px 0;
            border-radius: 5px;
        }}
        .info {{
            background-color: #e3f2fd;
            border-left: 4px solid #2196f3;
            padding: 15px;
            margin: 10px 0;
            border-radius: 5px;
        }}
        .success {{
            background-color: #e8f5e8;
            border-left: 4px solid #4caf50;
            padding: 15px;
            margin: 10px 0;
            border-radius: 5px;
        }}
        .metric {{
            display: inline-block;
            background: #3498db;
            color: white;
            padding: 5px 10px;
            border-radius: 20px;
            margin: 5px;
            font-size: 14px;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin: 20px 0;
        }}
        th, td {{
            border: 1px solid #ddd;
            padding: 12px;
            text-align: left;
        }}
        th {{
            background-color: #3498db;
            color: white;
        }}
        tr:nth-child(even) {{
            background-color: #f2f2f2;
        }}
        .priority-high {{
            color: #f44336;
            font-weight: bold;
        }}
        .priority-medium {{
            color: #ff9800;
            font-weight: bold;
        }}
        .priority-low {{
            color: #4caf50;
            font-weight: bold;
        }}
        .action-plan {{
            background: #f8f9fa;
            padding: 20px;
            border-radius: 5px;
            margin: 20px 0;
        }}
        .timestamp {{
            text-align: right;
            color: #666;
            font-size: 12px;
            margin-top: 30px;
        }}
        .redirect-chain {{
            background: #f5f5f5;
            padding: 10px;
            border-radius: 5px;
            margin: 10px 0;
        }}
        .redirect-step {{
            margin: 5px 0;
            padding: 5px;
            border-left: 2px solid #3498db;
            padding-left: 10px;
        }}
        .url-variant {{
            margin: 15px 0;
            padding: 15px;
            border-radius: 5px;
            background-color: #f8f9fa;
        }}
        .url-variant-header {{
            font-weight: bold;
            margin-bottom: 10px;
            color: #2c3e50;
        }}
        .url-variant-success {{
            border-left: 4px solid #4caf50;
        }}
        .url-variant-error {{
            border-left: 4px solid #f44336;
        }}
        .url-variant-warning {{
            border-left: 4px solid #ff9800;
        }}
        .js-comparison {{
            display: flex;
            gap: 20px;
            margin: 20px 0;
        }}
        .js-column {{
            flex: 1;
            padding: 15px;
            border-radius: 5px;
        }}
        .js-with {{
            background-color: #e8f5e8;
        }}
        .js-without {{
            background-color: #ffebee;
        }}
        .js-diff {{
            background-color: #fff3e0;
            padding: 15px;
            border-radius: 5px;
            margin: 10px 0;
        }}
        .term-definition {{
            background-color: #f8f9fa;
            padding: 15px;
            border-radius: 5px;
            margin: 10px 0;
        }}
        .term-title {{
            font-weight: bold;
            color: #3498db;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>Technical SEO Audit Report</h1>
        <h2>Website: {url}</h2>
        <p><strong>Audit Date:</strong> {audit_date}</p>
        <p><strong>Audit Type:</strong> Comprehensive Technical SEO Audit</p>

        <h2>URL Variants Analysis</h2>
        {url_variants_section}

        <h2>JavaScript Rendering Analysis</h2>
        {js_rendering_section}

        <h2>Executive Summary</h2>
        {executive_summary}

        <h2>Step 1: Technical Audit Results</h2>

        <h3>HTTP Status & Redirects</h3>
        {redirects_section}

        <h3>Robots.txt Analysis</h3>
        {robots_section}

        <h3>Sitemap.xml Analysis</h3>
        {sitemap_section}

        <h3>SSL/TLS Security</h3>
        {ssl_section}

        <h2>Step 2: Performance Audit</h2>
        {performance_section}

        <h2>Step 3: On-Page SEO Analysis</h2>
        {on_page_section}

        <h2>Step 4: Content & UX Analysis</h2>
        {content_ux_section}

        <h2>Step 5: Crawlability & Indexing</h2>
        {crawlability_section}

        <h2>Step 6: Analytics & Tracking</h2>
        {analytics_section}

        <h2>Step 7: Backlinks & Authority</h2>
        {backlinks_section}

        <h2>Action Plan</h2>
        {action_plan}

        <h2>Appendix</h2>
        {appendix}

        <div class="timestamp">
            <p>Report generated on: {audit_date}</p>
            <p>Audit tool: Custom Python SEO Auditor</p>
            <p>Next recommended audit: 3 months</p>
        </div>
    </div>
</body>
</html>
        """
        
        # Generate URL variants section
        url_variants_html = ""
        for url, data in self.results['url_variants'].items():
            if "error" in data:
                url_variants_html += f"""
                <div class="url-variant url-variant-error">
                    <div class="url-variant-header">🔹 {url}</div>
                    <div>❌ Error: {data['error']}</div>
                </div>
                """
            else:
                status_class = "url-variant-success" if data['ok'] else "url-variant-warning"
                status_icon = "✅" if data['ok'] else "⚠️"
                
                redirect_chain_html = ""
                if data['redirect_chain']:
                    redirect_chain_html = "<div>🔁 Redirect chain:</div>"
                    for step in data['redirect_chain']:
                        redirect_chain_html += f"<div class=\"redirect-step\">{step}</div>"
                
                url_variants_html += f"""
                <div class="url-variant {status_class}">
                    <div class="url-variant-header">🔹 {url}</div>
                    <div>{status_icon} Status: {data['status']} | Final URL: {data['final_url']}</div>
                    {redirect_chain_html}
                </div>
                """
        
        # Generate JavaScript rendering section
        js_rendering_html = ""
        if not PLAYWRIGHT_AVAILABLE:
            js_rendering_html = """
            <div class="warning">
                <p><strong>JavaScript Rendering Analysis:</strong> Not available</p>
                <p>Playwright is not installed. Install with: pip install playwright</p>
            </div>
            """
        else:
            js_data = self.results['js_rendering']
            
            if 'error' in js_data.get('without_js', {}) or 'error' in js_data.get('with_js', {}):
                js_rendering_html = """
                <div class="warning">
                    <p><strong>JavaScript Rendering Analysis:</strong> Error occurred during analysis</p>
                </div>
                """
            else:
                without_js = js_data['without_js']
                with_js = js_data['with_js']
                
                js_rendering_html += f"""
                <div class="info">
                    <p><strong>Content Difference:</strong> {js_data['content_difference']}% more content with JavaScript</p>
                    <p><strong>Recommendation:</strong> {js_data['recommendation']}</p>
                </div>
                """
                
                # Show comparison table
                js_rendering_html += """
                <div class="js-comparison">
                    <div class="js-column js-with">
                        <h3>With JavaScript</h3>
                        <p><strong>Title:</strong> """ + (with_js.get('title', 'N/A') or 'N/A') + """</p>
                        <p><strong>Headings:</strong> """ + str(len(with_js.get('headings', []))) + """</p>
                        <p><strong>Paragraphs:</strong> """ + str(len(with_js.get('paragraphs', []))) + """</p>
                        <p><strong>Content Length:</strong> """ + str(with_js.get('content_length', 0)) + """ chars</p>
                    </div>
                    <div class="js-column js-without">
                        <h3>Without JavaScript</h3>
                        <p><strong>Title:</strong> """ + (without_js.get('title', 'N/A') or 'N/A') + """</p>
                        <p><strong>Headings:</strong> """ + str(len(without_js.get('headings', []))) + """</p>
                        <p><strong>Paragraphs:</strong> """ + str(len(without_js.get('paragraphs', []))) + """</p>
                        <p><strong>Content Length:</strong> """ + str(without_js.get('content_length', 0)) + """ chars</p>
                    </div>
                </div>
                """
                
                # Show missing elements
                if js_data['missing_elements']:
                    js_rendering_html += """
                    <div class="js-diff">
                        <h3>Missing Elements Without JavaScript:</h3>
                        <ul>
                    """
                    for element in js_data['missing_elements']:
                        js_rendering_html += f"<li>{element}</li>"
                    js_rendering_html += """
                        </ul>
                    </div>
                    """
                
                # Add explanations
                js_rendering_html += """
                <div class="term-definition">
                    <div class="term-title">Client-Side Rendering (CSR)</div>
                    <p>""" + js_data['explanation']['csr'] + """</p>
                </div>
                
                <div class="term-definition">
                    <div class="term-title">Server-Side Rendering (SSR)</div>
                    <p>""" + js_data['explanation']['ssr'] + """</p>
                </div>
                
                <div class="term-definition">
                    <div class="term-title">Incremental Static Regeneration (ISR)</div>
                    <p>""" + js_data['explanation']['isr'] + """</p>
                </div>
                """
        
        # Generate executive summary
        critical_issues = []
        if not self.results['robots_txt']['exists']:
            critical_issues.append("<li><strong>Missing robots.txt file</strong> - Search engines cannot understand crawling instructions</li>")
        if not self.results['sitemap_xml']['exists']:
            critical_issues.append("<li><strong>Missing sitemap.xml file</strong> - Poor site structure discovery for search engines</li>")
        if self.results['redirects'] and not self.results['final_url'].startswith('https://'):
            critical_issues.append("<li><strong>No HTTPS enforcement</strong> - HTTP version accessible without redirect to HTTPS</li>")
        if not self.results['on_page']['title']:
            critical_issues.append("<li><strong>Missing title tag</strong> - Important for SEO and search engine ranking</li>")
        
        # Add JS rendering issues to critical issues
        if self.results['js_rendering'].get('content_difference', 0) > 50:
            critical_issues.append("<li><strong>Major content missing without JavaScript</strong> - Search engines may not index all content</li>")
        
        medium_issues = []
        if self.results['images']['missing_alt'] > 0:
            medium_issues.append(f"<li><strong>Missing alt attributes</strong> - {self.results['images']['missing_alt']} images missing alt text</li>")
        if self.results['images']['large_images']:
            medium_issues.append(f"<li><strong>Large images</strong> - {len(self.results['images']['large_images'])} images larger than 200KB</li>")
        if not self.results['mobile']['viewport']:
            medium_issues.append("<li><strong>Missing viewport meta tag</strong> - Affects mobile-friendliness</li>")
        
        # Add JS rendering issues to medium issues
        if 20 < self.results['js_rendering'].get('content_difference', 0) <= 50:
            medium_issues.append("<li><strong>Some content missing without JavaScript</strong> - Consider SSR or ISR</li>")
        
        positive_findings = [
            "<li>Website loads successfully and is accessible</li>",
            f"<li>Final URL: {self.results['final_url']}</li>"
        ]
        if self.results['ssl']['valid']:
            positive_findings.append("<li>SSL certificate is valid and properly configured</li>")
        if self.results['analytics']['ga']:
            positive_findings.append("<li>Google Analytics tracking is implemented</li>")
        if self.results['js_rendering'].get('content_difference', 0) <= 20:
            positive_findings.append("<li>JavaScript rendering is well optimized for search engines</li>")
        
        executive_summary = f"""
        <div class="critical">
            <h3>Critical Issues Found</h3>
            <ul>
                {"".join(critical_issues) if critical_issues else "<li>No critical issues found</li>"}
            </ul>
        </div>

        <div class="warning">
            <h3>Medium Priority Issues</h3>
            <ul>
                {"".join(medium_issues) if medium_issues else "<li>No medium priority issues found</li>"}
            </ul>
        </div>

        <div class="info">
            <h3>Positive Findings</h3>
            <ul>
                {"".join(positive_findings)}
            </ul>
        </div>
        """
        
        # Generate redirects section
        redirects_html = ""
        if self.results['redirects']:
            redirects_html = f"""
            <div class="info">
                <p><strong>Redirect Chain Detected:</strong></p>
                <div class="redirect-chain">
                    {"".join([f'<div class="redirect-step">{r["status_code"]} → {r["url"]}</div>' for r in self.results['redirects']])}
                    <div class="redirect-step">{self.results['status_code']} → {self.results['final_url']}</div>
                </div>
            </div>
            """
        else:
            redirects_html = '<div class="success"><p>No redirects detected. Direct access to final URL.</p></div>'
        
        # Generate robots.txt section
        if self.results['robots_txt']['exists']:
            robots_html = f"""
            <div class="success">
                <p><strong>Status:</strong> <span class="metric">200 OK</span></p>
                <p><strong>URL:</strong> {urljoin(self.url, '/robots.txt')}</p>
                <p><strong>Disallow Rules:</strong> {len(self.results['robots_txt']['disallows'])}</p>
                <p><strong>Allow Rules:</strong> {len(self.results['robots_txt']['allows'])}</p>
            </div>
            """
        else:
            robots_html = f"""
            <div class="critical">
                <p><strong>Status:</strong> <span class="metric">404 Not Found</span></p>
                <p><strong>URL:</strong> {urljoin(self.url, '/robots.txt')}</p>
                <p><strong>Impact:</strong> Search engines cannot understand crawling instructions</p>
                <p><strong>Recommendation:</strong> Create robots.txt file with appropriate rules</p>
            </div>
            """
        
        # Generate sitemap.xml section
        if self.results['sitemap_xml']['exists']:
            sitemap_html = f"""
            <div class="success">
                <p><strong>Status:</strong> <span class="metric">200 OK</span></p>
                <p><strong>URL:</strong> {urljoin(self.url, '/sitemap.xml')}</p>
                <p><strong>URLs in Sitemap:</strong> {len(self.results['sitemap_xml']['urls'])}</p>
            </div>
            """
        else:
            sitemap_html = f"""
            <div class="critical">
                <p><strong>Status:</strong> <span class="metric">404 Not Found</span></p>
                <p><strong>URL:</strong> {urljoin(self.url, '/sitemap.xml')}</p>
                <p><strong>Impact:</strong> Poor site structure discovery for search engines</p>
                <p><strong>Recommendation:</strong> Create sitemap.xml and submit to search engines</p>
            </div>
            """
        
        # Generate SSL section
        if self.results['ssl']['valid']:
            ssl_html = f"""
            <div class="success">
                <p><strong>Status:</strong> Valid SSL Certificate</p>
                <p><strong>Issuer:</strong> {self.results['ssl']['issuer']}</p>
                <p><strong>Expiry Date:</strong> {self.results['ssl']['expiry']}</p>
                <p><strong>TLS Version:</strong> {self.results['ssl']['tls_version']}</p>
            </div>
            """
        else:
            ssl_html = f"""
            <div class="critical">
                <p><strong>Status:</strong> SSL Certificate Issues</p>
                <p><strong>Details:</strong> {self.results['ssl']['issuer']}</p>
                <p><strong>Impact:</strong> Security risk, potential SEO ranking penalty</p>
                <p><strong>Recommendation:</strong> Fix SSL certificate configuration</p>
            </div>
            """
        
        # Generate performance section
        performance_html = """
        <div class="info">
            <p><strong>Note:</strong> Detailed performance metrics require additional tools like Google PageSpeed Insights</p>
            <p><strong>Recommendations:</strong></p>
            <ul>
                <li>Run Google PageSpeed Insights for detailed performance metrics</li>
                <li>Check Core Web Vitals (LCP, CLS, FID)</li>
                <li>Optimize images and implement caching</li>
                <li>Minify CSS/JS files</li>
            </ul>
        </div>
        """
        
        # Generate on-page section
        on_page_html = ""
        if self.results['on_page']['title']:
            on_page_html += f'<div class="success"><p><strong>Title Tag:</strong> {self.results["on_page"]["title"]}</p></div>'
        else:
            on_page_html += '<div class="critical"><p><strong>Title Tag:</strong> Missing</p></div>'
            
        if self.results['on_page']['meta_description']:
            on_page_html += f'<div class="success"><p><strong>Meta Description:</strong> {self.results["on_page"]["meta_description"]}</p></div>'
        else:
            on_page_html += '<div class="warning"><p><strong>Meta Description:</strong> Missing</p></div>'
            
        if self.results['on_page']['headings']:
            heading_counts = {}
            for h in self.results['on_page']['headings']:
                level = h['level']
                heading_counts[level] = heading_counts.get(level, 0) + 1
            
            heading_summary = ", ".join([f"H{level}: {count}" for level, count in sorted(heading_counts.items())])
            on_page_html += f'<div class="info"><p><strong>Heading Structure:</strong> {heading_summary}</p></div>'
        else:
            on_page_html += '<div class="warning"><p><strong>Heading Structure:</strong> No headings found</p></div>'
        
        # Generate content & UX section
        content_ux_html = ""
        if self.results['images']['total'] > 0:
            content_ux_html += f'<div class="info"><p><strong>Total Images:</strong> {self.results["images"]["total"]}</p></div>'
            
            if self.results['images']['missing_alt'] > 0:
                content_ux_html += f'<div class="warning"><p><strong>Images Missing Alt:</strong> {self.results["images"]["missing_alt"]}</p></div>'
            else:
                content_ux_html += '<div class="success"><p><strong>Images Missing Alt:</strong> None</p></div>'
                
            if self.results['images']['large_images']:
                content_ux_html += f'<div class="warning"><p><strong>Large Images (>200KB):</strong> {len(self.results["images"]["large_images"])}</p></div>'
            else:
                content_ux_html += '<div class="success"><p><strong>Large Images (>200KB):</strong> None</p></div>'
                
            if self.results['images']['mixed_content']:
                content_ux_html += f'<div class="critical"><p><strong>Mixed Content:</strong> {len(self.results["images"]["mixed_content"])} HTTP resources on HTTPS page</p></div>'
            else:
                content_ux_html += '<div class="success"><p><strong>Mixed Content:</strong> None detected</p></div>'
        else:
            content_ux_html += '<div class="info"><p><strong>Images:</strong> No images found</p></div>'
        
        if self.results['mobile']['viewport']:
            content_ux_html += '<div class="success"><p><strong>Viewport Meta Tag:</strong> Present</p></div>'
        else:
            content_ux_html += '<div class="warning"><p><strong>Viewport Meta Tag:</strong> Missing</p></div>'
        
        # Generate crawlability section
        crawlability_html = ""
        if self.results['crawlability']['broken_links']:
            crawlability_html += f'<div class="critical"><p><strong>Broken Links:</strong> {len(self.results["crawlability"]["broken_links"])}</p></div>'
        else:
            crawlability_html += '<div class="success"><p><strong>Broken Links:</strong> None detected</p></div>'
            
        if self.results['crawlability']['robots_meta']:
            crawlability_html += f'<div class="warning"><p><strong>Robots Meta Tags:</strong> {len(self.results["crawlability"]["robots_meta"])} pages with noindex/nofollow</p></div>'
        else:
            crawlability_html += '<div class="success"><p><strong>Robots Meta Tags:</strong> No noindex/nofollow detected</p></div>'
            
        if self.results['sitemap_xml']['exists']:
            crawlability_html += f'<div class="info"><p><strong>Sitemap Coverage:</strong> {self.results["crawlability"]["sitemap_coverage"]}% of URLs accessible</p></div>'
        
        # Generate analytics section
        analytics_html = ""
        if self.results['analytics']['ga']:
            analytics_html += '<div class="success"><p><strong>Google Analytics:</strong> Detected</p></div>'
        else:
            analytics_html += '<div class="warning"><p><strong>Google Analytics:</strong> Not detected</p></div>'
            
        if self.results['analytics']['gtm']:
            analytics_html += '<div class="success"><p><strong>Google Tag Manager:</strong> Detected</p></div>'
        else:
            analytics_html += '<div class="warning"><p><strong>Google Tag Manager:</strong> Not detected</p></div>'
            
        if self.results['analytics']['gsc']:
            analytics_html += '<div class="success"><p><strong>Google Search Console:</strong> Verified</p></div>'
        else:
            analytics_html += '<div class="warning"><p><strong>Google Search Console:</strong> Not verified</p></div>'
        
        # Generate backlinks section
        backlinks_html = """
        <div class="info">
            <p><strong>Status:</strong> External analysis required</p>
            <p><strong>Recommendations:</strong></p>
            <ul>
                <li>Use tools like Ahrefs, SEMrush for backlink analysis</li>
                <li>Check for toxic or spam links</li>
                <li>Analyze top referring domains</li>
                <li>Monitor domain authority trends</li>
            </ul>
        </div>
        """
        
        # Generate action plan
        action_plan_html = """
        <div class="action-plan">
            <h3>Immediate Fixes (Critical Priority)</h3>
            <table>
                <tr>
                    <th>Issue</th>
                    <th>Action</th>
                    <th>Priority</th>
                    <th>Estimated Time</th>
                </tr>
        """
        
        if not self.results['robots_txt']['exists']:
            action_plan_html += """
                <tr>
                    <td>Missing robots.txt</td>
                    <td>Create and upload robots.txt file</td>
                    <td class="priority-high">High</td>
                    <td>1 hour</td>
                </tr>
            """
        
        if not self.results['sitemap_xml']['exists']:
            action_plan_html += """
                <tr>
                    <td>Missing sitemap.xml</td>
                    <td>Generate and submit XML sitemap</td>
                    <td class="priority-high">High</td>
                    <td>2 hours</td>
                </tr>
            """
        
        if self.results['redirects'] and not self.results['final_url'].startswith('https://'):
            action_plan_html += """
                <tr>
                    <td>No HTTPS enforcement</td>
                    <td>Implement 301 redirect HTTP to HTTPS</td>
                    <td class="priority-high">High</td>
                    <td>1 hour</td>
                </tr>
            """
        
        if not self.results['on_page']['title']:
            action_plan_html += """
                <tr>
                    <td>Missing title tag</td>
                    <td>Add unique title tag to all pages</td>
                    <td class="priority-high">High</td>
                    <td>2 hours</td>
                </tr>
            """
        
        # Add JS rendering fixes
        if self.results['js_rendering'].get('content_difference', 0) > 50:
            action_plan_html += """
                <tr>
                    <td>Major content missing without JS</td>
                    <td>Implement SSR or ISR for better SEO</td>
                    <td class="priority-high">High</td>
                    <td>40 hours</td>
                </tr>
            """
        
        action_plan_html += """
            </table>
        </div>
        
        <div class="action-plan">
            <h3>Medium Term Fixes</h3>
            <table>
                <tr>
                    <th>Issue</th>
                    <th>Action</th>
                    <th>Priority</th>
                    <th>Estimated Time</th>
                </tr>
        """
        
        if self.results['images']['missing_alt'] > 0:
            action_plan_html += f"""
                <tr>
                    <td>Missing alt attributes</td>
                    <td>Add alt text to {self.results['images']['missing_alt']} images</td>
                    <td class="priority-medium">Medium</td>
                    <td>{self.results['images']['missing_alt']} hours</td>
                </tr>
            """
        
        if self.results['images']['large_images']:
            action_plan_html += """
                <tr>
                    <td>Large images</td>
                    <td>Compress images to under 200KB</td>
                    <td class="priority-medium">Medium</td>
                    <td>4 hours</td>
                </tr>
            """
        
        if not self.results['mobile']['viewport']:
            action_plan_html += """
                <tr>
                    <td>Missing viewport meta</td>
                    <td>Add viewport meta tag to all pages</td>
                    <td class="priority-medium">Medium</td>
                    <td>1 hour</td>
                </tr>
            """
        
        # Add JS rendering fixes for medium priority
        if 20 < self.results['js_rendering'].get('content_difference', 0) <= 50:
            action_plan_html += """
                <tr>
                    <td>Some content missing without JS</td>
                    <td>Consider implementing SSR or ISR</td>
                    <td class="priority-medium">Medium</td>
                    <td>20 hours</td>
                </tr>
            """
        
        action_plan_html += """
            </table>
        </div>
        
        <div class="action-plan">
            <h3>Long Term Improvements</h3>
            <table>
                <tr>
                    <th>Issue</th>
                    <th>Action</th>
                    <th>Priority</th>
                    <th>Estimated Time</th>
                </tr>
                <tr>
                    <td>Performance optimization</td>
                    <td>Run PageSpeed Insights and implement fixes</td>
                    <td class="priority-low">Low</td>
                    <td>16 hours</td>
                </tr>
                <tr>
                    <td>Structured data</td>
                    <td>Implement schema markup for rich snippets</td>
                    <td class="priority-low">Low</td>
                    <td>8 hours</td>
                </tr>
                <tr>
                    <td>Technical monitoring</td>
                    <td>Set up regular technical SEO audits</td>
                    <td class="priority-low">Low</td>
                    <td>Monthly</td>
                </tr>
            </table>
        </div>
        """
        
        # Generate appendix
        appendix_html = f"""
        <h3>Key URLs Tested</h3>
        <ul>
            <li><strong>Homepage:</strong> {self.url} - <span class="metric">{self.results['status_code']}</span></li>
            <li><strong>Final URL:</strong> {self.results['final_url']}</li>
            <li><strong>robots.txt:</strong> {urljoin(self.url, '/robots.txt')} - <span class="metric">{'200 OK' if self.results['robots_txt']['exists'] else '404 Not Found'}</span></li>
            <li><strong>sitemap.xml:</strong> {urljoin(self.url, '/sitemap.xml')} - <span class="metric">{'200 OK' if self.results['sitemap_xml']['exists'] else '404 Not Found'}</span></li>
        </ul>

        <h3>Recommended Tools</h3>
        <ul>
            <li>Google PageSpeed Insights - Performance analysis</li>
            <li>Google Search Console - Indexing and performance monitoring</li>
            <li>Screaming Frog - Technical SEO crawling</li>
            <li>Ahrefs/SEMrush - Backlink analysis</li>
            <li>Schema Markup Validator - Structured data testing</li>
        </ul>

        <h3>Next Steps</h3>
        <ol>
            <li>Implement immediate fixes (robots.txt, sitemap.xml, HTTPS redirect)</li>
            <li>Run comprehensive performance audit</li>
            <li>Verify analytics and tracking setup</li>
            <li>Implement structured data markup</li>
            <li>Set up regular monitoring schedule</li>
        </ol>
        """
        
        # Replace placeholders in template
        html_content = html_template.format(
            url=self.results['url'],
            audit_date=self.results['audit_date'],
            url_variants_section=url_variants_html,
            js_rendering_section=js_rendering_html,
            executive_summary=executive_summary,
            redirects_section=redirects_html,
            robots_section=robots_html,
            sitemap_section=sitemap_html,
            ssl_section=ssl_html,
            performance_section=performance_html,
            on_page_section=on_page_html,
            content_ux_section=content_ux_html,
            crawlability_section=crawlability_html,
            analytics_section=analytics_html,
            backlinks_section=backlinks_html,
            action_plan=action_plan_html,
            appendix=appendix_html
        )
        
        return html_content

def main():
    print("Python Site Audit Tool")
    print("=" * 50)
    
    # Check if Playwright is available
    if not PLAYWRIGHT_AVAILABLE:
        print("Warning: Playwright not available. JavaScript rendering analysis will be skipped.")
        print("Install with: pip install playwright")
        print("Then run: playwright install")
        print()
    
    # Create Report File directory if it doesn't exist
    report_dir = "Report File"
    if not os.path.exists(report_dir):
        os.makedirs(report_dir)
        print(f"Created directory: {report_dir}")
    
    # Get URL from user
    url = input("Enter the website URL to audit (e.g., https://example.com): ")
    
    # Validate URL
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    
    print(f"\nStarting audit for {url}...")
    
    # Create auditor instance
    auditor = SiteAuditor(url)
    
    # Run audit
    results = auditor.audit()
    
    # Generate HTML report
    html_report = auditor.generate_html_report()
    
    # Save report to file in Report File directory
    domain = urlparse(url).netloc
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{domain}_audit_{timestamp}.html"
    filepath = os.path.join(report_dir, filename)
    
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(html_report)
    
    print(f"\nAudit completed! Report saved as: {filepath}")
    print(f"Open {filepath} in your browser to view the report.")

if __name__ == "__main__":
    main()