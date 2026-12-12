"""Pure configuration and assignment primitives for pytest test groups."""

from pytest_cuke.test_groups.assignment import (
    TestGroupAssignment,
    TestGroupAssignmentSource,
    assign_test_group,
)
from pytest_cuke.test_groups.config import (
    DEFAULT_BARRIER_TIMEOUT,
    TestGroupConfiguration,
    TestGroupPathMapping,
    parse_test_group_configuration,
)
from pytest_cuke.test_groups.feature_tags import (
    TEST_GROUP_TAGS,
    MisplacedTestGroupTag,
    find_misplaced_test_group_tags,
)

__all__ = [
    "DEFAULT_BARRIER_TIMEOUT",
    "TEST_GROUP_TAGS",
    "MisplacedTestGroupTag",
    "TestGroupAssignment",
    "TestGroupAssignmentSource",
    "TestGroupConfiguration",
    "TestGroupPathMapping",
    "assign_test_group",
    "find_misplaced_test_group_tags",
    "parse_test_group_configuration",
]
