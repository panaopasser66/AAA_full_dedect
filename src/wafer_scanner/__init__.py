"""碳化硅半片晶圆自动扫描软件。

本包只负责扫描流程编排，不重新实现 SMC600 底层控制。
真实的运动控制由独立的 ``axis_control.smc600_controller.SMC600Controller`` 完成，
本包通过 ``hardware.stage_adapter.SMC600StageAdapter`` 适配它。
"""

__all__ = ["hardware", "scan", "processing", "output"]
