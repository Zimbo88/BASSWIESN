"""Shared database reads for room scenarios and scheduled actions."""

from sqlalchemy.orm import Session

from basswiesn.app.models import MultiroomScenario, ScheduledAction


class MultiroomRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def schedules(self) -> list[ScheduledAction]:
        return self.session.query(ScheduledAction).order_by(ScheduledAction.start_time, ScheduledAction.name).all()

    def schedule(self, schedule_id: int) -> ScheduledAction | None:
        return self.session.query(ScheduledAction).filter(ScheduledAction.id == schedule_id).one_or_none()

    def clear_schedules(self) -> int:
        return self.session.query(ScheduledAction).delete(synchronize_session=False)

    def scenarios(self) -> list[MultiroomScenario]:
        return self.session.query(MultiroomScenario).order_by(MultiroomScenario.name).all()

    def scenario_by_name(self, name: str) -> MultiroomScenario | None:
        return self.session.query(MultiroomScenario).filter(MultiroomScenario.name == name).one_or_none()

    def scenario(self, scenario_id: int) -> MultiroomScenario | None:
        return self.session.query(MultiroomScenario).filter(MultiroomScenario.id == scenario_id).one_or_none()

    def fresh_scenario(self, scenario_id: int) -> MultiroomScenario | None:
        # Other views can edit the scene, its station or radios while we wait
        # for ownership. Invalidate the whole snapshot before composition.
        self.session.expire_all()
        return self.session.get(MultiroomScenario, scenario_id)
