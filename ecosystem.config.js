// ============================================================
// PM2 生态配置文件 — SK海力士永续合约监控系统
//
// 常用命令：
//   pm2 start ecosystem.config.js          # 启动
//   pm2 restart skhynix-monitor            # 重启
//   pm2 stop    skhynix-monitor            # 停止
//   pm2 delete  skhynix-monitor            # 删除进程
//   pm2 logs    skhynix-monitor            # 实时日志
//   pm2 logs    skhynix-monitor --nostream # 查看历史日志
//   pm2 status                             # 查看所有进程状态
//   pm2 monit                              # 实时资源监控面板
//   pm2 save                               # 保存进程列表
//   pm2 startup                            # 设置开机自启
// ============================================================

module.exports = {
  apps: [
    {
      // ── 基本信息 ──────────────────────────────────────────
      name        : 'skhynix-monitor',        // pm2 进程名
      script      : 'server.py',              // 入口脚本
      interpreter : 'python3',               // 解释器

      // ── 工作目录（必须是绝对路径）─────────────────────────
      cwd         : '/home/user/webapp',

      // ── 运行参数 ──────────────────────────────────────────
      args        : '',                       // 传给 server.py 的参数（暂无）
      exec_mode   : 'fork',                  // python 用 fork 模式（非 cluster）
      instances   : 1,                       // 单实例

      // ── 自动重启策略 ──────────────────────────────────────
      autorestart : true,                    // 崩溃后自动重启
      watch       : false,                   // 不监听文件变化（数据文件会频繁写入）
      max_restarts: 10,                      // 最多重启 10 次，防止无限崩溃循环
      restart_delay: 3000,                   // 重启前等待 3 秒（ms）
      min_uptime  : '10s',                   // 启动稳定性判断：运行超过10s才算成功

      // ── 内存 / CPU 限制 ───────────────────────────────────
      max_memory_restart: '512M',            // 内存超 512MB 自动重启

      // ── 日志配置 ──────────────────────────────────────────
      // PM2 自身的进程日志（与 server.py 内部日志分开）
      out_file    : '/home/user/webapp/logs/pm2_out.log',
      error_file  : '/home/user/webapp/logs/pm2_err.log',
      merge_logs  : true,                    // stdout + stderr 合并
      log_date_format: 'YYYY-MM-DD HH:mm:ss', // 日志时间戳格式

      // ── 环境变量 ──────────────────────────────────────────
      env: {
        FLASK_ENV : 'production',
        PYTHONUNBUFFERED: '1',               // 禁止 Python 输出缓冲，日志实时写入
      },

      // ── 开发环境覆盖（pm2 start ... --env development）───
      env_development: {
        FLASK_ENV : 'development',
        FLASK_DEBUG: '0',
        PYTHONUNBUFFERED: '1',
      },
    }
  ]
};
