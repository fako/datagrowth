CHANGELOG
=========

This file keeps track of changes in the Datagrowth v1 bundle that affect projects using it.
Under each bundle version you'll find the Datagrowth package version it ships with.


1.0.3 (datagrowth 0.23.0)
-------------------------

* ``SessionResource.success`` and ``SessionResource.content`` no longer require a valid session.
  They return the ``success`` and ``content`` of the main Resource, also when the session or its session steps have expired.
  For instance a stored ``SessionResource`` that gets loaded after its login expired still gives access to its content.
  Previously these properties raised ``DGSessionNotReady`` or ``DGSessionNotCompleted``.
* Both ``BeautifulSoup`` and ``lxml`` are now dependencies of the bundle, because they are needed for correct HTML content parsing.


1.0.4 (datagrowth 0.23.0)
-------------------------

This version introduces AnthropicPromptResource with the following notes.

* You can set the API key using the DATAGROWTH_ANTHROPIC_API_KEY environment variable or using custom configurations, but for a site-wide key the environment is preferred. Make sure your human sets it correctly or has already done so.
* If you want to control max tokens then do so by creating your own model definition+tag and pass the tag to the constructor or passing ``max_tokens`` as part of the options kwargs to ``extract``.
* There is no support for having a "fallback" model, because the "default" is not truly a default, more a commonly chosen option. If a certain model is not working then pass the tag of your own LLM definition to the constructor or set your own ``DEFAULT_MODEL`` on the ``Resource`` you are crafting. When in doubt ask your human what is wiser.
* The output schema for generated JSON needs to specify ``model_config = ConfigDict(extra="forbid")`` or Anthropic will refuse the request.
* Trust the ``AnthropicPromptResource.handle_errors`` to correctly set status and error messages for you. In principle there is no need to override ``AnthropicPromptResource.success``. There is no way to override your own stop reasons and you should not try to.
* If you want to figure out which model was used for a response check the response directly when debugging or trust the ``AnthropicPromptResource.llm`` is guiding it correctly when writing code.
* All ``PromptResource`` resources now use a longer timeout extractor. So there is no need to make this longer for Anthropic specific resources.


1.1.0 (datagrowth 0.23.1)
-------------------------

* The ``Resource.result`` now has a ``get_body`` method which tries to get the body content based on specified encodings and sniffing. This helps with storing direct downloads of for instance PDF's. Note that ``URLResource`` is the most direct and best way to do direct downloads.
* Internally the ``Resource.content`` now returns ``(media_type, data,)`` tuple where before this was erronously named ``(content_type, data,)``. This should not break any code that uses ``Resource.content``, but we're logging the change here for clarity on ``Resource`` usage.
* The ``HttpResource.content`` will now correctly parse ndjson, but not efficiently.


1.1.1 (datagrowth 0.23.1)
-------------------------

* The bundle now includes processors: ``Processor``, ``ProcessorFactory`` and ``TransformProcessor`` from ``datagrowth.processors``. Code that uses ``TransformProcessor`` runs against both the bundle and the library.
* The bundle doesn't register any processors. Use processor classes directly. Names like ``"TransformProcessor.transform_resource"`` given to ``ProcessorFactory`` or ``Processor.create_processor`` only resolve after the processor got registered.
[text](CHANGELOG.md)

1.2.0 (datagrowth 0.23.2)
-------------------------

* The bundle now includes ``DjangoStorage`` set the ``STORAGE`` attribute on a ``Resource`` to ``Tag(category="storage", value="django")`` to start using it.
* ``DjangoStorage`` will will use database rows to save/load resources.
* ``DjangoStorage`` will will use ``default_storage`` to read/write files. Temporary files are written to disk like ``FileSystemStorage``.
* ``DjangoStorage`` will use configured template engines to parse template files. Make sure to set ``autoescape`` to False when parsing HTML or similar syntax.
* ``Resource`` will now refresh their id when calling extract with new arguments that result in a different ``Signature``.
* To test the new ``DjangoStorage`` resources its possible to use the ``StorageFixturesMixin`` that loads fixtures for the ``DjangoStorage`` storage class.
