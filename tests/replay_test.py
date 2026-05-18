from pathlib import Path
import os

from sc2.bot_ai import BotAI
from sc2.data import Race
from sc2.main import run_replay
from sc2.ids.unit_typeid import UnitTypeId


os.environ["SC2PATH"] = r"E:\Program Files\Battle.net\StarCraft II"


class ReplayObserver(BotAI):
    @property
    def race(self):
        return Race.Terran

    @race.setter
    def race(self, value):
        # 防止 run_replay 将 observer 设为 Race.NoRace 后触发 KeyError
        self._forced_race = Race.Terran

    async def on_start(self):
        print("Replay started")
        print(f"Observer race: {self.race}")
        print(f"Map center: {self.game_info.map_center}")

        # 调大可加快 replay 处理速度；太大会降低时间分辨率
        self.client.game_step = 8

    async def on_step(self, iteration: int):
        if iteration % 25 != 0:
            return

        print(
            f"[{self.time:6.1f}s] "
            f"own_units={self.units.amount}, "
            f"enemy_units={self.enemy_units.amount}, "
            f"own_structures={self.structures.amount}, "
            f"enemy_structures={self.enemy_structures.amount}, "
            f"own_marines={self.units(UnitTypeId.MARINE).amount}, "
            f"enemy_marines={self.enemy_units(UnitTypeId.MARINE).amount}"
        )

        if self.units.exists:
            await self.client.obs_move_camera(self.units.center)


def main():
    replay_path = Path("map_20260518_193811_TerranVsBuiltinAI.SC2Replay").resolve()

    if not replay_path.is_file():
        raise FileNotFoundError(f"Replay not found: {replay_path}")

    try:
        run_replay(
            ReplayObserver(),
            replay_path=str(replay_path),
            realtime=False,
        )
    except KeyError as e:
        # replay 正常结束后，部分 burnysc2 版本读取 game_result 会 KeyError: 0
        if e.args == (0,):
            print("Replay finished. Ignored burnysc2 game_result KeyError: 0.")
        else:
            raise


if __name__ == "__main__":
    main()