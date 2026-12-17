#!/bin/bash
# hk_quote.sh — 取港股行情（qt.gtimg.cn，中国大陆网络直连）
# 用法: hk_quote.sh 00700 [03690 ...]
# 输出: 代码 名称 现价 涨跌幅 最高 最低 成交额(亿) 市值(亿港元) PE 时间戳
set -euo pipefail

codes=""
for c in "$@"; do
    codes="${codes:+$codes,}hk${c}"
done

raw=$(curl -s --max-time 15 "https://qt.gtimg.cn/q=${codes}" | iconv -f GBK -t UTF-8 2>/dev/null || curl -s --max-time 15 "http://qt.gtimg.cn/q=${codes}" | iconv -f GBK -t UTF-8)

echo "代码     名称       现价      涨跌%   最高    最低    成交额(亿) 市值(亿HKD) PE      时间"
echo "$raw" | while IFS= read -r line; do
    # v_hk00700="100~腾讯控股~00700~..."
    body="${line#*=}"
    body="${body%\"}"
    IFS='~' read -r -a f <<< "$body"
    if [ "${#f[@]}" -lt 50 ]; then
        echo "解析失败: $line"
        continue
    fi
    turnover_hk=$(awk -v v="${f[37]}" 'BEGIN{printf "%.1f", v/1e8}')
    printf "%-8s %-10s %-9s %-7s %-7s %-7s %-10s %-11s %-8s %s\n" \
        "${f[2]}" "${f[1]}" "${f[3]}" "${f[32]}" "${f[33]}" "${f[34]}" \
        "$turnover_hk" "${f[44]}" "${f[39]}" "${f[30]}"
done
