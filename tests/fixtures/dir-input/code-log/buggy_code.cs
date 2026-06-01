public IActionResult SaveTreatmentPlan(TreatmentPlanDto dto)
{
    // BUG: previousHistory can be null when patient is new
    var lastDose = patient.TreatmentHistory.Last().Dose;
    plan.BaseDose = lastDose;
    _repository.Save(plan);
    return Ok();
}