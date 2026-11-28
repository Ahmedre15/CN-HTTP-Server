from pathlib import Path
from threading import Lock

PROJECT_ROOT = Path(__file__).resolve().parent
PUBLIC_DIR = PROJECT_ROOT / 'public'


class RequestMonitor:
    stats = {
        'total_requests': 0,
        'get_requests': 0,
        'post_requests': 0,
        'status_200': 0,
        'status_201': 0,
        'status_404': 0,
        'status_400': 0,
        'status_413': 0,
        'status_408': 0,
        'status_500': 0,
        'total_response_time_ms': 0.0,
        'avg_response_time': '0.00',
    }
    _stats_lock = Lock()

    @classmethod
    def record(cls, method, path, status_code, response_time_ms=0.0):
        with cls._stats_lock:
            cls.stats['total_requests'] += 1
            cls.stats['total_response_time_ms'] += response_time_ms
            average_ms = cls.stats['total_response_time_ms'] / cls.stats['total_requests']
            cls.stats['avg_response_time'] = f'{average_ms:.2f}'

            if method == 'GET':
                cls.stats['get_requests'] += 1
            elif method == 'POST':
                cls.stats['post_requests'] += 1

            if status_code == 200:
                cls.stats['status_200'] += 1
            elif status_code == 201:
                cls.stats['status_201'] += 1
            elif status_code == 404:
                cls.stats['status_404'] += 1
            elif status_code == 400:
                cls.stats['status_400'] += 1
            elif status_code == 413:
                cls.stats['status_413'] += 1
            elif status_code == 408:
                cls.stats['status_408'] += 1
            elif status_code == 500:
                cls.stats['status_500'] += 1

    @classmethod
    def dashboard_html(cls):
        template_path = PUBLIC_DIR / 'dashboard.html'
        template = template_path.read_text(encoding='utf-8')
        with cls._stats_lock:
            stats = cls.stats.copy()
        return template.format(**stats)
