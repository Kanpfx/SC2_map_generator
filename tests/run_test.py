# terran_vs_builtin.py

import os

# 1. 指定 StarCraft II 安装路径
os.environ["SC2PATH"] = r"E:\Program Files\Battle.net\StarCraft II"

import sc2
from sc2 import maps
from sc2.bot_ai import BotAI
from sc2.data import Race, Difficulty
from sc2.ids.unit_typeid import UnitTypeId
from sc2.main import run_game
from sc2.player import Bot, Computer


# 3. 地图名提取成参数
MAP_NAME = "map_20260518_193811"

# 2. 回放保存路径
REPLAY_PATH = f"{MAP_NAME}_TerranVsBuiltinAI.SC2Replay"


class SimpleTerranBot(BotAI):
    async def on_step(self, iteration: int):
        # 分配工人采矿
        await self.distribute_workers()

        # 训练 SCV
        for cc in self.townhalls.ready:
            if self.can_afford(UnitTypeId.SCV) and cc.is_idle:
                cc.train(UnitTypeId.SCV)

        # 建补给站
        if (
            self.supply_left < 4
            and not self.already_pending(UnitTypeId.SUPPLYDEPOT)
            and self.can_afford(UnitTypeId.SUPPLYDEPOT)
        ):
            worker = self.workers.random_or(None)
            if worker:
                await self.build(
                    UnitTypeId.SUPPLYDEPOT,
                    near=self.start_location.towards(self.game_info.map_center, 8),
                    build_worker=worker,
                )

        # 建兵营
        if (
            self.structures(UnitTypeId.SUPPLYDEPOT).ready
            and not self.structures(UnitTypeId.BARRACKS)
            and not self.already_pending(UnitTypeId.BARRACKS)
            and self.can_afford(UnitTypeId.BARRACKS)
        ):
            worker = self.workers.random_or(None)
            if worker:
                await self.build(
                    UnitTypeId.BARRACKS,
                    near=self.start_location.towards(self.game_info.map_center, 12),
                    build_worker=worker,
                )

        # 建气矿
        if (
            self.structures(UnitTypeId.BARRACKS).ready
            and self.can_afford(UnitTypeId.REFINERY)
            and self.vespene_geyser
            and not self.structures(UnitTypeId.REFINERY)
        ):
            worker = self.workers.random_or(None)
            geyser = self.vespene_geyser.closest_to(self.start_location)
            if worker:
                worker.build(UnitTypeId.REFINERY, geyser)

        # 训练陆战队员
        for barracks in self.structures(UnitTypeId.BARRACKS).ready:
            if self.can_afford(UnitTypeId.MARINE) and barracks.is_idle:
                barracks.train(UnitTypeId.MARINE)

        # 进攻逻辑
        marines = self.units(UnitTypeId.MARINE)

        if marines.amount >= 8:
            target = self.enemy_start_locations[0]
            for marine in marines.idle:
                marine.attack(target)
        else:
            rally_point = self.start_location.towards(self.game_info.map_center, 20)
            for marine in marines.idle:
                marine.attack(rally_point)


def main():
    builtin_ai_difficulty = Difficulty.Medium

    run_game(
        maps.get(MAP_NAME),
        [
            Bot(Race.Terran, SimpleTerranBot()),
            Computer(Race.Terran, builtin_ai_difficulty),
        ],
        realtime=False,
        save_replay_as=REPLAY_PATH,
    )


if __name__ == "__main__":
    main()