"""最小风险移动测试脚本。

流程：
  1. 打开控制卡
  2. 配置四个轴
  3. 读取四个轴当前位置
  4. 对指定轴执行 +TEST_DELTA 用户单位相对移动
  5. 等待停止
  6. 读取当前位置
  7. 再执行 -TEST_DELTA 移动回原位
  8. 保存日志（smc600_move_log.csv，由控制器自动写入）
  9. 关闭控制卡

安全：初始 DRY_RUN=True，只打印将要调用的 DLL 函数，不真正移动。
确认无误后再改成 False。
"""
from __future__ import annotations

from smc600_controller import SMC600Controller, AXIS_CONFIG, SmcError

# ===================== 配置项（务必先确认） ===================== #
TEST_AXIS = 1          # 要测试的轴号（0/1/2/3）
TEST_DELTA = 0.05      # 单步移动量（用户单位，例如 mm 或 degree）
DRY_RUN = True         # True=只打印不动；确认无误后改 False 才真正移动

# 连接参数（按现场实际修改）
CARD_NO = 0
LINK = "ethernet"      # "ethernet" 或 "serial"
ADDRESS = "192.168.5.11"
BAUDRATE = 115200
WAIT_TIMEOUT_S = 30
# ============================================================== #


def main():
    print("=" * 60)
    print(f"最小移动测试  DRY_RUN={DRY_RUN}  TEST_AXIS={TEST_AXIS}  TEST_DELTA={TEST_DELTA}")
    if DRY_RUN:
        print(">>> 当前为 DRY_RUN，仅打印 DLL 调用，不会真正移动 <<<")
    print("=" * 60)

    if TEST_AXIS not in AXIS_CONFIG:
        raise SystemExit(f"TEST_AXIS={TEST_AXIS} 非法，仅允许 {sorted(AXIS_CONFIG)}")

    ctrl = SMC600Controller(
        card_no=CARD_NO, link=LINK, address=ADDRESS, baudrate=BAUDRATE, dry_run=DRY_RUN,
    )

    # 1. 打开控制卡
    ctrl.open()
    try:
        # 2. 配置四个轴
        ctrl.configure_all_axes()

        # 3. 读取四个轴当前位置
        print("\n--- 初始位置 ---")
        for axis in sorted(AXIS_CONFIG):
            print(f"  axis={axis} ({AXIS_CONFIG[axis]['name']}): {ctrl.get_position(axis):.4f}")

        start = ctrl.get_position(TEST_AXIS)
        print(f"\n测试轴 {TEST_AXIS} 起始位置: {start:.4f}")

        # 4~5. +TEST_DELTA 相对移动并等待停止
        print(f"\n--- 正向 +{TEST_DELTA} ---")
        ctrl.move_relative(TEST_AXIS, +TEST_DELTA, wait=True)

        # 6. 读取当前位置
        mid = ctrl.get_position(TEST_AXIS)
        print(f"正向后位置: {mid:.4f}")

        # 7. -TEST_DELTA 移动回原位
        print(f"\n--- 反向 -{TEST_DELTA}（回原位）---")
        ctrl.move_relative(TEST_AXIS, -TEST_DELTA, wait=True)

        end = ctrl.get_position(TEST_AXIS)
        print(f"回原位后位置: {end:.4f}")

        if not DRY_RUN:
            residual = end - start
            print(f"\n回原误差: {residual:+.4f} 用户单位")

        # 8. 日志已由控制器逐条写入
        print(f"\n日志文件: {ctrl.log_file}")

    except SmcError as exc:
        print(f"\n[错误] {exc}")
    finally:
        # 9. 关闭控制卡
        ctrl.close()
    print("测试结束。")


if __name__ == "__main__":
    main()
