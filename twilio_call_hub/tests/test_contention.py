"""Use the native integration fixture with randomly named disposable InnoDB tables."""

import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import frappe
from vobiz_click_to_call.services import incoming_routing
from vobiz_click_to_call.tests import test_database_concurrency as fixture
from vobiz_system_call.api import lifecycle

from twilio_call_hub.api.call import mark_mapping_busy
from twilio_call_hub.services import authorization


@unittest.skipUnless(os.getenv("VOBIZ_TEST_SITE"), "requires explicit local test site")
class Contention(unittest.TestCase):
    connect = classmethod(fixture.DatabaseConcurrencyTests.connect.__func__)
    tearDownClass = classmethod(fixture.DatabaseConcurrencyTests.tearDownClass.__func__)

    @classmethod
    def setUpClass(cls):
        fixture.DatabaseConcurrencyTests.setUpClass.__func__(cls)
        table = "vobiz_test_hub_" + uuid4().hex
        with cls.admin.cursor() as cursor:
            cursor.execute(
                f"ALTER TABLE {cls.tables['tabVobiz User Mapping']} ADD custom_allow_twilio INT DEFAULT 1"
            )
            cursor.execute(f"""CREATE TABLE {table} (name varchar(64) PRIMARY KEY,
                reference_doctype varchar(64), reference_name varchar(64), user varchar(64),
                start_time datetime) ENGINE=InnoDB""")
        cls.tables["tabTwilio Hub Call Log"] = table

    def setUp(self):
        fixture.DatabaseConcurrencyTests.setUp(self)
        with self.admin.cursor() as cursor:
            cursor.execute(f"""UPDATE {self.tables["tabVobiz User Mapping"]} SET
                availability_status='Available',current_call_log='',accept_calls=1""")
        self.admin.commit()
        self.barrier = threading.Barrier(2)
        self.stack.enter_context(
            patch.object(
                lifecycle.core_call, "get_user_mapping", return_value={"name": "MAP"}
            )
        )
        self.adapter.get_value = self.get_value
        self.adapter.set_value = self.set_value
        self.stack.enter_context(patch.object(frappe, "flags", frappe._dict()))
        self.stack.enter_context(patch.object(frappe, "get_doc", self.doc))
        self.stack.enter_context(patch.object(frappe, "publish_realtime"))
        self.stack.enter_context(
            patch.object(frappe, "throw", side_effect=frappe.ValidationError)
        )
        self.stack.enter_context(
            patch.object(lifecycle, "get_working_hours_block_reason", return_value=None)
        )
        self.stack.enter_context(
            patch.object(authorization, "today", return_value="2026-09-11")
        )

    def get_value(self, dt, name, field, **kwargs):
        if dt == "CRM Lead":
            return self.adapter.sql(
                "SELECT name FROM `tabVobiz Call Log` WHERE name=%s FOR UPDATE", name
            )[0][0]
        return 1 if dt == "User" else "AGENT"

    def set_value(self, dt, name, fields, **kwargs):
        self.adapter.sql(
            "UPDATE `tabVobiz User Mapping` SET availability_status=%s,accept_calls=%s,current_call_log=%s WHERE name=%s",
            (
                fields["availability_status"],
                fields["accept_calls"],
                fields["current_call_log"],
                name,
            ),
        )

    def doc(self, dt, name, for_update):
        self.assertTrue(for_update)
        row = self.adapter.sql(
            "SELECT * FROM `tabVobiz User Mapping` WHERE name=%s FOR UPDATE",
            name,
            as_dict=True,
        )[0]
        row.as_dict = lambda: dict(row)
        return row

    def attempt(self, kind):
        conn = self.adapter.local.connection = self.connect()
        try:
            self.barrier.wait(5)
            if kind == "inbound":
                incoming_routing.reserve_agent("AGENT", "INBOUND")
            elif kind == "native":
                m = lifecycle.lock_mapping("AGENT")
                lifecycle.assert_available(m)
                mark_mapping_busy(m.name, "NATIVE")
            elif kind.startswith("lead"):
                # Serialize two accepted attempts by one agent across different records.
                # Simulate immediate completion so availability cannot mask the daily cap.
                m = authorization.agent("AGENT", lock=True)
                authorization.check_limits(
                    dict(max_calls_per_user_per_day=1),
                    frappe._dict(doctype="CRM Lead", name=kind),
                    m.user,
                )
                self.adapter.sql(
                    "INSERT INTO `tabTwilio Hub Call Log` VALUES (%s,'CRM Lead',%s,%s,'2026-09-11')",
                    (kind, kind, m.user),
                )
            elif kind.startswith("hub"):
                m = authorization.agent("AGENT", lock=True)
                mark_mapping_busy(m.name, kind)
            else:
                authorization.check_limits(
                    dict(max_call_attempts_per_reference_per_day=1),
                    frappe._dict(doctype="CRM Lead", name="CALL"),
                    kind,
                )
                self.adapter.sql(
                    "INSERT INTO `tabTwilio Hub Call Log` VALUES (%s,'CRM Lead','CALL',%s,'2026-09-11')",
                    (kind, kind),
                )
            conn.commit()
            return True
        except (frappe.ValidationError, incoming_routing.RouteContended):
            conn.rollback()
            return False
        finally:
            conn.close()

    def race(self, *kinds):
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(self.attempt, kinds)), 1)

    def test_native_browser_vs_hub(self):
        self.race("hub", "native")

    def test_agent_limit_across_different_references(self):
        with self.admin.cursor() as cursor:
            cursor.execute(
                f"""INSERT INTO {self.tables["tabVobiz Call Log"]} (name) VALUES ('lead1'),('lead2')"""
            )
            cursor.execute(f"""INSERT INTO {self.tables["tabTwilio Hub Call Log"]} VALUES
                ('prior','CRM Lead','lead1','AGENT','2026-09-10 23:59:59')""")
        self.admin.commit()
        self.race("lead1", "lead2")
        with self.admin.cursor() as cursor:
            cursor.execute(
                f"""SELECT COUNT(*) FROM {self.tables["tabTwilio Hub Call Log"]} WHERE user='AGENT'"""
            )
            self.assertEqual(cursor.fetchone()[0], 2)

    def test_inbound(self):
        self.race("hub", "inbound")

    def test_two_tabs(self):
        self.race("hub1", "hub2")

    def test_shared_reference_limit(self):
        self.race("agent1", "agent2")
