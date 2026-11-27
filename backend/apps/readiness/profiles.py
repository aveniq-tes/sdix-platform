from apps.policy.models import AccessGrant
PROFILE_VERSION="sdix-readiness-profiles-0.1"
PROFILES={
 AccessGrant.Purpose.QUALITY:{"action":AccessGrant.Action.DATA_READ,"required_claims":[]},
 AccessGrant.Purpose.RESEARCH:{"action":AccessGrant.Action.DATA_READ,"required_claims":["origin","collection","rights","limitation"]},
 AccessGrant.Purpose.TRAINING:{"action":AccessGrant.Action.TRAIN,"required_claims":["origin","collection","rights","representativeness","limitation"]},
 AccessGrant.Purpose.EVALUATION:{"action":AccessGrant.Action.EVALUATE,"required_claims":["origin","collection","rights","representativeness","limitation"]},
 AccessGrant.Purpose.SERVICE:{"action":AccessGrant.Action.INFERENCE,"required_claims":["origin","collection","rights","limitation"]},
 AccessGrant.Purpose.PUBLICATION:{"action":AccessGrant.Action.PUBLISH,"required_claims":["origin","rights"]},
 AccessGrant.Purpose.REDISTRIBUTION:{"action":AccessGrant.Action.REDISTRIBUTE,"required_claims":["origin","rights"]},
}
