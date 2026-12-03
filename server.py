#!/usr/bin/env python3
"""
SKHynix (SK海力士) 永续合约资金费率监控系统
每分钟抓取一次资金费率和价格，提供API接口，前端实时展示
"""

import json
import os
import time
import threading
import logging
from datetime import datetime, timezone
from flask import Flask, jsonify, send_from_directory, request
from flask_cors import CORS
import requests

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler('logs/server.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

app = Flask(__name__, static_folder='static')
CORS(app)

DATA_DIR = 'data'
os.makedirs(DATA_DIR, exist_ok=True)

# OKX API endpoints
OKX_FUNDING_RATE_URL = "https://www.okx.com/api/v5/public/funding-rate"
OKX_TICKER_URL = "https://www.okx.com/api/v5/market/ticker"
INST_ID = "SKHYNIX-USDT-SWAP"

# 内存缓存最近数据（最多保留3天 = 4320条）
MAX_MEMORY_RECORDS = 4320
memory_data = []
data_lock = threading.Lock()

# 斜率计算窗口（5分钟 = 5条记录）
SLOPE_WINDOW = 5


def load_jsonl_files_to_memory():
    """
    启动时从磁盘JSONL文件加载历史数据到memory_data。
    加载最近7天的所有文件，按时间戳排序后保留最新MAX_MEMORY_RECORDS条。
    防止重启后内存缓存为空导致API数据断档。
    """
    global memory_data
    all_records = []
    
    try:
        files = sorted([
            f for f in os.listdir(DATA_DIR)
            if f.startswith('skhynix_') and f.endswith('.jsonl')
        ])
        # 只读最近7个文件（节省内存）
        recent_files = files[-7:] if len(files) > 7 else files
        
        for fname in recent_files:
            fpath = os.path.join(DATA_DIR, fname)
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                            # 确保有ts_ms字段，否则根据timestamp补充
                            if 'ts_ms' not in rec and 'timestamp' in rec:
                                try:
                                    dt = datetime.fromisoformat(
                                        rec['timestamp'].replace('Z', '+00:00')
                                    )
                                    rec['ts_ms'] = int(dt.timestamp() * 1000)
                                except Exception:
                                    pass
                            all_records.append(rec)
                        except json.JSONDecodeError:
                            pass
            except Exception as e:
                logger.warning(f"Could not read {fpath}: {e}")
        
        # 按时间戳排序
        all_records.sort(key=lambda r: r.get('ts_ms', 0))
        
        # 只保留最新MAX_MEMORY_RECORDS条
        loaded = all_records[-MAX_MEMORY_RECORDS:]
        
        with data_lock:
            memory_data = loaded
        
        logger.info(
            f"[STARTUP] Loaded {len(loaded)} records from {len(recent_files)} JSONL file(s). "
            f"Data range: {loaded[0].get('timestamp','?')[:19] if loaded else 'N/A'} "
            f"→ {loaded[-1].get('timestamp','?')[:19] if loaded else 'N/A'}"
        )
    except Exception as e:
        logger.error(f"[STARTUP] Failed to load JSONL data: {e}")


def get_data_filename(dt=None):
    """按日期获取JSONL文件路径"""
    if dt is None:
        dt = datetime.now()
    date_str = dt.strftime('%Y-%m-%d')
    return os.path.join(DATA_DIR, f"skhynix_{date_str}.jsonl")


def fetch_okx_data():
    """从OKX抓取资金费率和价格"""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json',
    }
    
    result = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'ts_ms': int(time.time() * 1000),
        'funding_rate': None,
        'next_funding_time': None,
        'mark_price': None,
        'last_price': None,
        'index_price': None,
        'error': None
    }
    
    try:
        # 抓取资金费率
        fr_resp = requests.get(
            OKX_FUNDING_RATE_URL,
            params={'instId': INST_ID},
            headers=headers,
            timeout=10
        )
        fr_data = fr_resp.json()
        
        if fr_data.get('code') == '0' and fr_data.get('data'):
            d = fr_data['data'][0]
            fr_raw = d.get('fundingRate', '0') or '0'
            nfr_raw = d.get('nextFundingRate', '0') or '0'
            nft_raw = d.get('nextFundingTime', '0') or '0'
            result['funding_rate'] = float(fr_raw) * 100  # 转为百分比
            result['next_funding_rate'] = float(nfr_raw) * 100
            result['next_funding_time'] = int(nft_raw) if nft_raw else None
        else:
            result['error'] = f"funding rate API error: {fr_data.get('msg', 'unknown')}"
            logger.warning(f"Funding rate fetch failed: {fr_data}")
            
    except Exception as e:
        result['error'] = str(e)
        logger.error(f"Error fetching funding rate: {e}")
    
    try:
        # 抓取价格
        tk_resp = requests.get(
            OKX_TICKER_URL,
            params={'instId': INST_ID},
            headers=headers,
            timeout=10
        )
        tk_data = tk_resp.json()
        
        if tk_data.get('code') == '0' and tk_data.get('data'):
            d = tk_data['data'][0]
            result['last_price'] = float(d.get('last', 0))
            result['mark_price'] = float(d.get('markPx', 0)) if d.get('markPx') else None
            result['open_24h'] = float(d.get('open24h', 0))
            result['high_24h'] = float(d.get('high24h', 0))
            result['low_24h'] = float(d.get('low24h', 0))
            result['vol_24h'] = float(d.get('vol24h', 0))
        else:
            logger.warning(f"Ticker fetch failed: {tk_data}")
            
    except Exception as e:
        logger.error(f"Error fetching ticker: {e}")
    
    # 尝试获取mark price
    try:
        mk_resp = requests.get(
            "https://www.okx.com/api/v5/public/mark-price",
            params={'instId': INST_ID, 'instType': 'SWAP'},
            headers=headers,
            timeout=10
        )
        mk_data = mk_resp.json()
        if mk_data.get('code') == '0' and mk_data.get('data'):
            result['mark_price'] = float(mk_data['data'][0].get('markPx', 0))
    except Exception as e:
        logger.error(f"Error fetching mark price: {e}")
    
    return result


def calculate_slope(records, field='funding_rate'):
    """计算斜率（每5分钟的变化速率），归一化到-1到1之间"""
    if len(records) < 2:
        return 0.0
    
    values = [r.get(field) for r in records if r.get(field) is not None]
    if len(values) < 2:
        return 0.0
    
    # 简单线性回归斜率
    n = len(values)
    x_mean = (n - 1) / 2
    y_mean = sum(values) / n
    
    numerator = sum((i - x_mean) * (values[i] - y_mean) for i in range(n))
    denominator = sum((i - x_mean) ** 2 for i in range(n))
    
    if denominator == 0:
        return 0.0
    
    raw_slope = numerator / denominator
    
    # 归一化：每分钟变化0.01%对应slope=1，-0.01%对应slope=-1
    # 5分钟窗口中的斜率单位是%/min
    normalized = max(-1.0, min(1.0, raw_slope / 0.01))
    return round(normalized, 4)


def classify_situation(records):
    """
    情况判断：
    情况1: 股价涨 + 费率涨 → 诱多 (大于0.4%需注意)
    情况2: 股价跌 + 费率涨 → 加速跌 (低点在4小时最后1小时)
    情况3: 股价涨 + 费率回落 → 真涨
    情况4: 费率很低 → 股价无序波动
    """
    if len(records) < 6:
        return "unknown", ""
    
    recent = records[-6:]
    current = records[-1]
    past = records[-6]
    
    fr_current = current.get('funding_rate', 0) or 0
    fr_past = past.get('funding_rate', 0) or 0
    price_current = current.get('last_price', 0) or 0
    price_past = past.get('last_price', 0) or 0
    
    price_up = price_current > price_past
    fr_up = fr_current > fr_past
    fr_very_low = abs(fr_current) < 0.05
    
    if fr_very_low:
        return "situation4", "费率极低，股价无序波动"
    elif price_up and fr_up:
        if fr_current > 0.4:
            return "situation1_alert", f"⚠️ 诱多警告！股价↑+费率↑，费率={fr_current:.4f}%"
        return "situation1", f"股价↑+费率↑，疑似诱多，费率={fr_current:.4f}%"
    elif not price_up and fr_up:
        return "situation2", f"股价↓+费率↑，加速下跌，注意4小时最后1小时低点"
    elif price_up and not fr_up:
        return "situation3", f"股价↑+费率↓，真实上涨信号"
    else:
        return "situation_other", f"股价↓+费率↓"


def is_settlement_hour(ts_ms):
    """判断是否在资金费率结算节点（0,4,8,12,16,20 UTC），节点后5分钟内"""
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return dt.hour in [0, 4, 8, 12, 16, 20] and dt.minute < 5


def save_record(record):
    """保存记录到JSONL文件"""
    dt = datetime.fromisoformat(record['timestamp'].replace('Z', '+00:00'))
    filename = get_data_filename(dt)
    
    try:
        with open(filename, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
    except Exception as e:
        logger.error(f"Error saving record: {e}")


def collect_data():
    """主数据收集函数，每分钟执行一次"""
    global memory_data
    
    logger.info(f"Fetching data for {INST_ID}...")
    record = fetch_okx_data()
    
    with data_lock:
        # 计算斜率（基于最近5条记录）
        recent_5 = memory_data[-SLOPE_WINDOW:] if len(memory_data) >= SLOPE_WINDOW else memory_data[:]
        record['slope'] = calculate_slope(recent_5 + [record])
        
        # 标记是否超过0.4%
        fr = record.get('funding_rate', 0) or 0
        record['is_high_funding'] = abs(fr) > 0.4
        record['is_settlement_hour'] = is_settlement_hour(record['ts_ms'])
        
        # 情况分类
        situation, desc = classify_situation(memory_data)
        record['situation'] = situation
        record['situation_desc'] = desc
        
        # 加入内存
        memory_data.append(record)
        if len(memory_data) > MAX_MEMORY_RECORDS:
            memory_data = memory_data[-MAX_MEMORY_RECORDS:]
    
    # 保存到文件
    save_record(record)
    
    logger.info(
        f"Data collected: price={record.get('last_price')}, "
        f"funding_rate={record.get('funding_rate'):.4f}%, "
        f"slope={record.get('slope')}, "
        f"situation={record.get('situation')}"
    )


def data_collection_loop():
    """后台数据收集循环，每60秒执行一次"""
    while True:
        try:
            collect_data()
        except Exception as e:
            logger.error(f"Data collection error: {e}")
        time.sleep(60)


# ==================== API Routes ====================

@app.route('/')
def index():
    return send_from_directory('static', 'index.html')


@app.route('/favicon.ico')
def favicon():
    return '', 204


@app.route('/api/latest')
def get_latest():
    """获取最新数据"""
    with data_lock:
        if not memory_data:
            return jsonify({'error': 'No data yet'}), 404
        return jsonify(memory_data[-1])


@app.route('/api/history')
def get_history():
    """获取历史数据（支持limit参数）"""
    limit = request.args.get('limit', 1440, type=int)  # 默认24小时
    limit = min(limit, MAX_MEMORY_RECORDS)
    
    with data_lock:
        data = memory_data[-limit:] if len(memory_data) > limit else memory_data[:]
    
    return jsonify({
        'count': len(data),
        'data': data
    })


@app.route('/api/dates')
def get_dates():
    """获取已有历史数据的日期列表"""
    dates = []
    try:
        for f in sorted(os.listdir(DATA_DIR)):
            if f.startswith('skhynix_') and f.endswith('.jsonl'):
                date = f.replace('skhynix_', '').replace('.jsonl', '')
                dates.append(date)
    except Exception as e:
        logger.error(f"Error listing dates: {e}")
    
    return jsonify({'dates': dates})


@app.route('/api/history/<date>')
def get_history_by_date(date):
    """获取指定日期的历史数据"""
    filename = os.path.join(DATA_DIR, f"skhynix_{date}.jsonl")
    
    if not os.path.exists(filename):
        return jsonify({'error': f'No data for date {date}'}), 404
    
    records = []
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    
    return jsonify({
        'date': date,
        'count': len(records),
        'data': records
    })


@app.route('/api/stats')
def get_stats():
    """获取统计信息"""
    with data_lock:
        if not memory_data:
            return jsonify({'error': 'No data'})
        
        frs = [r['funding_rate'] for r in memory_data if r.get('funding_rate') is not None]
        prices = [r['last_price'] for r in memory_data if r.get('last_price') is not None]
        
        high_funding_count = sum(1 for r in memory_data if r.get('is_high_funding'))
        settlement_count = sum(1 for r in memory_data if r.get('is_settlement_hour'))
        
        return jsonify({
            'total_records': len(memory_data),
            'funding_rate': {
                'current': frs[-1] if frs else None,
                'min': min(frs) if frs else None,
                'max': max(frs) if frs else None,
                'avg': sum(frs)/len(frs) if frs else None
            },
            'price': {
                'current': prices[-1] if prices else None,
                'min': min(prices) if prices else None,
                'max': max(prices) if prices else None
            },
            'alerts': {
                'high_funding_count': high_funding_count,
                'settlement_hour_count': settlement_count
            },
            'latest_situation': memory_data[-1].get('situation') if memory_data else None,
            'latest_situation_desc': memory_data[-1].get('situation_desc') if memory_data else None
        })


@app.route('/api/trigger')
def trigger_collect():
    """手动触发数据收集（测试用）"""
    try:
        collect_data()
        with data_lock:
            return jsonify(memory_data[-1] if memory_data else {})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    logger.info("Starting SKHynix Funding Rate Monitor...")
    logger.info(f"Monitoring: {INST_ID}")
    
    # ★ 第一步：从磁盘JSONL恢复历史数据，防止重启后内存为空
    load_jsonl_files_to_memory()
    
    # 立即采集一次数据
    try:
        collect_data()
    except Exception as e:
        logger.error(f"Initial data collection failed: {e}")
    
    # 启动后台数据收集线程
    collector_thread = threading.Thread(target=data_collection_loop, daemon=True)
    collector_thread.start()
    logger.info("Data collector started (60s interval)")
    
    # 启动Flask服务
    app.run(host='0.0.0.0', port=8080, debug=False)
